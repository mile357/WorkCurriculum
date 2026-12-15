"""Encrypted DB-stored curriculum packs (`shared_db` & `individual`), assignments, immutable `ind-*` clones, and validate+preview import."""

from __future__ import annotations

import copy
import json
import re
import secrets
import sqlite3
from pathlib import Path
from typing import Any, Dict, List, Mapping, Optional, Set, Tuple, Union

from lc_engine import authz, graph, icons, packs, perf_cache
from lc_engine.audit_log import record_security_event
from lc_engine.db import DB_INTEGRITY_ERRORS, DB_LOCK, DB_OPERATIONAL_ERRORS, utc_now_iso
from lc_engine.errors import ConflictError, ForbiddenError, NotFoundError, ValidationError
from lc_engine.org import get_ancestor_ids, get_descendant_ids

VALID_SCOPES = ("shared_db", "individual")
VALID_ENTITY_TYPES = ("domain", "skill", "quiz", "icon")
VALID_ASSIGNMENT_TARGETS = ("org", "user", "subtree")

MAX_IMPORT_DOMAINS = 200
MAX_IMPORT_SKILLS = 1000
MAX_IMPORT_QUIZZES = 200
MAX_IMPORT_ICONS = 200

_PACK_ID_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,63}$")
_DOMAIN_ID_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,63}$")
_SKILL_ID_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,63}\.[a-z0-9][a-z0-9_-]{0,63}$")

_IND_PACK_FORBIDDEN_MSG = "Not authorized to access this pack."
_ASSIGNMENT_FORBIDDEN_MSG = "You do not have permission to revoke this assignment."

_ALLOWED_CLONE_OVERRIDE_KEYS = {
    "name",
    "summary",
    "skill_type",
    "scale",
    "work_context",
    "resources",
    "experience_level",
    "unlock_rules",
    "order",
}


class RevisionConflictError(ConflictError):
    """HTTP 409 carrying the authoritative `current_revision` for optimistic concurrency."""

    def __init__(self, message: str, current_revision: int) -> None:
        super().__init__(message)
        self.current_revision = int(current_revision)
        self.payload = {"current_revision": int(current_revision)}


class ImportValidationError(ValidationError):
    """HTTP 400 carrying structured validation `errors`, `warnings`, and `preview`."""

    def __init__(
        self,
        message: str,
        errors: List[str],
        warnings: List[str],
        preview: Dict[str, Any],
    ) -> None:
        super().__init__(message)
        self.errors = list(errors)
        self.warnings = list(warnings)
        self.preview = preview
        self.payload = {
            "errors": self.errors,
            "warnings": self.warnings,
            "preview": self.preview,
        }


def _slugify(text: str, max_len: int = 40) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", str(text or "").lower()).strip("-")
    slug = slug[:max_len].strip("-")
    return slug or "item"


def _parse_json_dict(raw: Any) -> Dict[str, Any]:
    if isinstance(raw, dict):
        return copy.deepcopy(raw)
    if not isinstance(raw, str) or not raw.strip():
        return {}
    try:
        parsed = json.loads(raw)
        return parsed if isinstance(parsed, dict) else {}
    except (ValueError, TypeError):
        return {}


def _parse_expected_revision(raw: Any, required: bool = True) -> Optional[int]:
    if raw is None:
        if required:
            raise ValidationError("expected_revision is required.")
        return None
    if isinstance(raw, bool) or not isinstance(raw, int):
        raise ValidationError("expected_revision must be an integer.")
    if raw < 0:
        raise ValidationError("expected_revision must be >= 0.")
    return raw


def _parse_optional_int(raw: Any, field_name: str) -> Optional[int]:
    if raw is None or raw == "":
        return None
    if isinstance(raw, bool):
        raise ValidationError(f"{field_name} must be an integer.")
    try:
        return int(raw)
    except (TypeError, ValueError) as exc:
        raise ValidationError(f"{field_name} must be an integer.") from exc


def _normalize_ring_titles(raw: Any) -> Dict[str, str]:
    if raw is None:
        return {}
    if not isinstance(raw, dict):
        raise ValidationError("ring_titles must be an object.")
    out: Dict[str, str] = {}
    for k, v in raw.items():
        ks = str(k).strip()
        vs = str(v).strip()
        if ks and vs:
            out[ks] = vs
    return out


def _serialize_pack_row(
    row: sqlite3.Row,
    entities: Optional[List[Dict[str, Any]]] = None,
    assignments: Optional[List[Dict[str, Any]]] = None,
) -> Dict[str, Any]:
    ring_titles = _parse_json_dict(row["ring_titles_json"])
    metadata = _parse_json_dict(row["metadata_json"])
    scope = str(row["scope"])
    out: Dict[str, Any] = {
        "pack_id": row["pack_id"],
        "id": row["pack_id"],
        "scope": scope,
        "pack_scope": scope,
        "is_individual": scope == "individual",
        "owner_user_id": row["owner_user_id"],
        "name": row["name"],
        "version": row["version"],
        "description": row["description"],
        "tree_id": row["tree_id"],
        "tree_name": row["tree_name"],
        "tree_description": row["tree_description"],
        "ring_titles": ring_titles,
        "ring_horizon_label": row["ring_horizon_label"],
        "metadata": metadata,
        "revision": int(row["revision"]),
        "disabled": bool(row["disabled"]),
        "created_by": row["created_by"],
        "updated_by": row["updated_by"],
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
    }
    if entities is not None:
        out["entities"] = entities
    if assignments is not None:
        out["assignments"] = assignments
    return out


def _serialize_entity_row(row: sqlite3.Row) -> Dict[str, Any]:
    return {
        "pack_id": row["pack_id"],
        "entity_type": row["entity_type"],
        "entity_id": row["entity_id"],
        "payload": _parse_json_dict(row["payload_json"]),
        "content_hash": row["content_hash"],
        "disabled": bool(row["disabled"]),
        "updated_at": row["updated_at"],
    }


def _serialize_assignment_row(row: sqlite3.Row) -> Dict[str, Any]:
    keys = row.keys()
    target_user_name = row["target_user_name"] if "target_user_name" in keys else None
    return {
        "id": int(row["id"]),
        "pack_id": row["pack_id"],
        "target_type": row["target_type"],
        "target_user_id": row["target_user_id"],
        "target_user_name": target_user_name,
        "assigned_by": row["assigned_by"],
        "created_at": row["created_at"],
        "revoked_at": row["revoked_at"],
    }


def _viewer_can_read_shared_db(conn: sqlite3.Connection, viewer: Mapping[str, Any]) -> bool:
    if authz.can_manage_curriculum(viewer):
        return True
    if not authz._is_active_user(viewer):
        return False
    return bool(get_descendant_ids(conn, int(viewer["id"])))


def _require_pack_write_authz(
    conn: sqlite3.Connection,
    actor: Mapping[str, Any],
    scope: str,
    owner_user_id: Optional[int],
) -> None:
    if scope == "individual":
        if owner_user_id is None or not authz.can_author_individual_pack(conn, actor, int(owner_user_id)):
            raise ForbiddenError("You do not have permission to modify this individual curriculum pack.")
    else:
        if not authz.can_manage_curriculum(actor):
            raise ForbiddenError("Curriculum authoring permission required.")


def _require_pack_read_authz(
    conn: sqlite3.Connection,
    viewer: Mapping[str, Any],
    scope: str,
    owner_user_id: Optional[int],
) -> None:
    if scope == "individual":
        if owner_user_id is None or not authz.can_view_individual_pack(conn, viewer, int(owner_user_id)):
            raise ForbiddenError(_IND_PACK_FORBIDDEN_MSG)
    else:
        if not _viewer_can_read_shared_db(conn, viewer):
            raise ForbiddenError("You do not have permission to view shared database curriculum packs.")


def _filter_visible_assignments(
    conn: sqlite3.Connection,
    viewer: Mapping[str, Any],
    rows: List[sqlite3.Row],
) -> List[Dict[str, Any]]:
    """Filter `curriculum_assignments` rows to only those `viewer` is authorized to see.

    - `is_super_admin`: sees all assignments.
    - Pure `can_author_curricula` (no direct/indirect reports): sees ONLY `target_type == 'org'`.
    - Line Managers (have descendants): see `target_type == 'org'` plus `user`/`subtree`
      targeting self or a descendant in `get_descendant_ids(conn, viewer['id'])`.
    - Owners / ICs: see `user`/`subtree` targeting self only.
    """
    is_super = bool(viewer.get("is_super_admin"))
    if is_super:
        return [_serialize_assignment_row(r) for r in rows]

    viewer_id = int(viewer["id"])
    is_author = authz.can_manage_curriculum(viewer)
    descendants = get_descendant_ids(conn, viewer_id)
    is_line_mgr = bool(descendants)
    is_pure_author = bool(is_author and not is_line_mgr)

    out: List[Dict[str, Any]] = []
    for r in rows:
        ttype = str(r["target_type"])
        tuid = r["target_user_id"]
        if ttype == "org":
            if is_author or is_line_mgr:
                out.append(_serialize_assignment_row(r))
        else:
            if is_pure_author:
                continue
            if tuid is not None and (int(tuid) == viewer_id or int(tuid) in descendants):
                out.append(_serialize_assignment_row(r))
    return out


def _load_other_shared_db_entities(
    conn: sqlite3.Connection,
    exclude_pack_id: Optional[str] = None,
) -> Tuple[Dict[str, Dict[str, Any]], Dict[str, Dict[str, Any]], Dict[str, Dict[str, Any]], Dict[str, Dict[str, Any]]]:
    """Return `(packs, domains, skills, quizzes)` across all `shared_db` packs except `exclude_pack_id`."""
    packs_out: Dict[str, Dict[str, Any]] = {}
    domains_out: Dict[str, Dict[str, Any]] = {}
    skills_out: Dict[str, Dict[str, Any]] = {}
    quizzes_out: Dict[str, Dict[str, Any]] = {}
    with DB_LOCK:
        if exclude_pack_id:
            pack_rows = conn.execute(
                "SELECT * FROM db_packs WHERE scope = 'shared_db' AND pack_id != ? ORDER BY pack_id ASC",
                (exclude_pack_id,),
            ).fetchall()
            ent_rows = conn.execute(
                """
                SELECT e.pack_id, e.entity_type, e.entity_id, e.payload_json
                FROM db_pack_entities e
                JOIN db_packs p ON p.pack_id = e.pack_id
                WHERE p.scope = 'shared_db' AND e.pack_id != ?
                ORDER BY e.pack_id ASC, e.entity_type ASC, e.entity_id ASC
                """,
                (exclude_pack_id,),
            ).fetchall()
        else:
            pack_rows = conn.execute(
                "SELECT * FROM db_packs WHERE scope = 'shared_db' ORDER BY pack_id ASC"
            ).fetchall()
            ent_rows = conn.execute(
                """
                SELECT e.pack_id, e.entity_type, e.entity_id, e.payload_json
                FROM db_pack_entities e
                JOIN db_packs p ON p.pack_id = e.pack_id
                WHERE p.scope = 'shared_db'
                ORDER BY e.pack_id ASC, e.entity_type ASC, e.entity_id ASC
                """
            ).fetchall()

    for pr in pack_rows:
        pid = str(pr["pack_id"])
        packs_out[pid] = {
            "id": pid,
            "name": pr["name"],
            "version": pr["version"],
            "pack_scope": "shared_db",
            "is_individual": False,
            "owner_user_id": None,
        }
    for er in ent_rows:
        pid = str(er["pack_id"])
        etype = str(er["entity_type"])
        eid = str(er["entity_id"])
        payload = _parse_json_dict(er["payload_json"])
        payload["pack_id"] = pid
        if etype == "domain":
            payload["id"] = eid
            domains_out[eid] = payload
        elif etype == "skill":
            payload["id"] = eid
            skills_out[eid] = payload
        elif etype == "quiz":
            payload["domain_id"] = str(payload.get("domain_id") or eid)
            quizzes_out[payload["domain_id"]] = payload
    return packs_out, domains_out, skills_out, quizzes_out


# ---------------------------------------------------------------------------
# Per-subject catalog merge (`catalog_for`)
# ---------------------------------------------------------------------------


def _domain_sort_key(item: Tuple[str, Dict[str, Any]]) -> Tuple[int, int, str]:
    did, dom = item
    try:
        ring = int(dom.get("ring", 99))
    except (TypeError, ValueError):
        ring = 99
    try:
        order = int(dom.get("order", 999))
    except (TypeError, ValueError):
        order = 999
    return (ring, order, did)


def _skill_sort_key(item: Tuple[str, Dict[str, Any]]) -> Tuple[str, int, str]:
    sid, sk = item
    try:
        order = int(sk.get("order", 999))
    except (TypeError, ValueError):
        order = 999
    return (str(sk.get("domain_id", "")), order, sid)


def _fetch_applicable_db_pack_headers(
    conn: sqlite3.Connection,
    subject_id: int,
    include_disabled: bool = False,
) -> List[sqlite3.Row]:
    sid = int(subject_id)
    ancestors = get_ancestor_ids(conn, sid)
    subtree_roots = sorted(set(ancestors) | {sid})
    placeholders = ",".join("?" for _ in subtree_roots)
    disabled_clause = "" if include_disabled else "AND p.disabled = 0"

    try:
        with DB_LOCK:
            return conn.execute(
                f"""
                SELECT DISTINCT p.*
                FROM db_packs p
                LEFT JOIN curriculum_assignments a
                  ON a.pack_id = p.pack_id AND a.revoked_at IS NULL
                WHERE (
                    (p.scope = 'individual' AND p.owner_user_id = ?)
                    OR (
                        p.scope = 'shared_db'
                        AND a.id IS NOT NULL
                        AND (
                            a.target_type = 'org'
                            OR (a.target_type = 'user' AND a.target_user_id = ?)
                            OR (a.target_type = 'subtree' AND a.target_user_id IN ({placeholders}))
                        )
                    )
                )
                {disabled_clause}
                ORDER BY CASE WHEN p.scope = 'shared_db' THEN 0 ELSE 1 END, p.pack_id ASC
                """,
                (sid, sid, *subtree_roots),
            ).fetchall()
    except DB_OPERATIONAL_ERRORS:
        return []


def _fetch_db_pack_entities(
    conn: sqlite3.Connection,
    pack_ids: List[str],
) -> Dict[str, List[sqlite3.Row]]:
    if not pack_ids:
        return {}
    p_placeholders = ",".join("?" for _ in pack_ids)
    try:
        with DB_LOCK:
            ent_rows = conn.execute(
                f"""
                SELECT *
                FROM db_pack_entities
                WHERE pack_id IN ({p_placeholders})
                ORDER BY pack_id ASC, entity_type ASC, entity_id ASC
                """,
                tuple(pack_ids),
            ).fetchall()
    except DB_OPERATIONAL_ERRORS:
        return {}

    by_pack: Dict[str, List[sqlite3.Row]] = {pid: [] for pid in pack_ids}
    for er in ent_rows:
        by_pack.setdefault(str(er["pack_id"]), []).append(er)
    return by_pack


def _fetch_applicable_db_packs(
    conn: sqlite3.Connection,
    subject_id: int,
    include_disabled: bool = False,
) -> Tuple[List[sqlite3.Row], Dict[str, List[sqlite3.Row]]]:
    pack_rows = _fetch_applicable_db_pack_headers(conn, subject_id, include_disabled=include_disabled)
    if not pack_rows:
        return [], {}
    pack_ids = [str(r["pack_id"]) for r in pack_rows]
    return pack_rows, _fetch_db_pack_entities(conn, pack_ids)


def catalog_for(
    conn: Optional[sqlite3.Connection],
    subject_id: int,
    packs_dir: Optional[Union[str, Path]] = None,
    include_disabled: bool = False,
) -> Dict[str, Any]:
    """Return a subject-scoped catalog merging filesystem packs with DB packs assigned to `subject_id`.

    Strictly isolates `individual` packs to their `owner_user_id` and forces `peer_mentorable = False`
    on every skill inside an `individual` pack.
    """
    base_entry, search_dirs_key, fs_fingerprint, db_key, catalog_gen = (
        packs._load_base_catalog_entry(
            conn, packs_dir=packs_dir, include_disabled=include_disabled
        )
    )
    if conn is None:
        return perf_cache.materialize_catalog(base_entry)

    sid = int(subject_id)
    pack_rows = _fetch_applicable_db_pack_headers(
        conn, sid, include_disabled=include_disabled
    )
    if not pack_rows:
        return perf_cache.materialize_catalog(base_entry)

    org_gen = perf_cache.get_org_gen(conn)
    applicable_sig = tuple(
        (str(r["pack_id"]), int(r["revision"]), int(r["disabled"]), str(r["updated_at"]))
        for r in pack_rows
    )
    subject_cache_key = (
        db_key,
        catalog_gen,
        org_gen,
        search_dirs_key,
        fs_fingerprint,
        bool(include_disabled),
        sid,
        base_entry["eval_sig"],
        applicable_sig,
    )
    cached_sub = perf_cache.get_subject_catalog_entry(subject_cache_key)
    if cached_sub is not None:
        return perf_cache.materialize_catalog(cached_sub)

    pack_ids = [str(r["pack_id"]) for r in pack_rows]
    entities_by_pack = _fetch_db_pack_entities(conn, pack_ids)

    # Read-only base template: shallow-copy top-level containers and pack headers only
    # (never mutate individual filesystem domain/skill/quiz/icon dicts in place).
    base = base_entry["template"]
    packs_all: Dict[str, Dict[str, Any]] = {
        pid: dict(pmeta) for pid, pmeta in (base.get("packs") or {}).items()
    }
    domains_all: Dict[str, Dict[str, Any]] = dict(base.get("domains") or {})
    skills_all: Dict[str, Dict[str, Any]] = dict(base.get("skills") or {})
    quizzes_all: Dict[str, Dict[str, Any]] = dict(base.get("quizzes") or {})
    icons_out: Dict[str, Dict[str, Any]] = dict(base.get("icons") or {})
    warnings: List[Dict[str, Any]] = list(base.get("warnings") or ())
    disabled_pack_set: Set[str] = set(base.get("disabled_pack_ids") or ())
    fs_disabled_domain_set: Set[str] = set(base.get("disabled_domain_ids") or ())
    fs_disabled_skill_set: Set[str] = set(base.get("disabled_skill_ids") or ())
    db_domain_ids_loaded: Set[str] = set()
    db_skill_ids_loaded: Set[str] = set()
    db_disabled_domain_set: Set[str] = set()
    db_disabled_skill_set: Set[str] = set()

    for prow in pack_rows:
        pid = str(prow["pack_id"])
        if pid in packs_all:
            warnings.append(
                {
                    "code": "db_pack_id_collision",
                    "pack_id": pid,
                    "entity_id": pid,
                    "message": f"Skipped DB pack '{pid}' because a pack with the same ID is already loaded.",
                }
            )
            continue

        scope = str(prow["scope"])
        is_ind = scope == "individual"
        owner_uid = prow["owner_user_id"]
        pack_disabled = bool(prow["disabled"])
        ring_titles = _parse_json_dict(prow["ring_titles_json"])
        metadata = _parse_json_dict(prow["metadata_json"])
        ents = entities_by_pack.get(pid, [])

        dom_count = 0
        sk_count = 0
        icon_count = 0
        pack_domains_disabled: Set[str] = set()

        # Pass 1: icons & domains
        for er in ents:
            etype = str(er["entity_type"])
            eid = str(er["entity_id"])
            ent_disabled = bool(er["disabled"]) or pack_disabled
            payload = _parse_json_dict(er["payload_json"])
            if etype == "icon":
                if not ent_disabled or include_disabled:
                    if isinstance(payload.get("shapes"), list) and isinstance(payload.get("viewBox"), list):
                        icons_out[eid] = payload
                        icon_count += 1
                    elif isinstance(payload.get("svg"), str):
                        try:
                            icons_out[eid] = icons.parse_svg_icon_text(payload["svg"], label=eid)
                            icon_count += 1
                        except ValueError:
                            pass
            elif etype == "domain":
                if eid in domains_all:
                    warnings.append(
                        {
                            "code": "domain_id_collision",
                            "pack_id": pid,
                            "entity_id": eid,
                            "message": f"DB pack '{pid}' skipped duplicate domain '{eid}'.",
                        }
                    )
                    continue
                dom = copy.deepcopy(payload)
                dom["id"] = eid
                dom["pack_id"] = pid
                dom["pack_scope"] = scope
                dom["is_individual"] = is_ind
                dom["owner_user_id"] = owner_uid
                dom["pack_disabled"] = pack_disabled
                dom["disabled"] = ent_disabled
                dom["is_overridden"] = False
                dom["base_hash"] = er["content_hash"]
                db_domain_ids_loaded.add(eid)
                if ent_disabled:
                    db_disabled_domain_set.add(eid)
                    pack_domains_disabled.add(eid)
                if include_disabled or not ent_disabled:
                    domains_all[eid] = dom
                dom_count += 1

        # Pass 2: skills & quizzes
        for er in ents:
            etype = str(er["entity_type"])
            eid = str(er["entity_id"])
            ent_disabled = bool(er["disabled"]) or pack_disabled
            payload = _parse_json_dict(er["payload_json"])
            if etype == "skill":
                if eid in skills_all:
                    warnings.append(
                        {
                            "code": "skill_id_collision",
                            "pack_id": pid,
                            "entity_id": eid,
                            "message": f"DB pack '{pid}' skipped duplicate skill '{eid}'.",
                        }
                    )
                    continue
                sk = copy.deepcopy(payload)
                sk["id"] = eid
                dom_id = str(sk.get("domain_id") or "")
                sk["domain_id"] = dom_id
                if "skill_type" not in sk or sk["skill_type"] is None:
                    sk["skill_type"] = "capability"
                if "resources" not in sk or sk["resources"] is None:
                    sk["resources"] = []
                if "work_context" not in sk or sk["work_context"] is None:
                    sk["work_context"] = []
                # Individual packs strictly disallow peer mentoring.
                sk["peer_mentorable"] = (
                    False if (is_ind or eid.startswith("ind-") or sk.get("peer_mentorable") is False) else True
                )
                if "experience_level" not in sk:
                    sk["experience_level"] = None
                sk["pack_id"] = pid
                sk["pack_scope"] = scope
                sk["is_individual"] = is_ind
                sk["owner_user_id"] = owner_uid
                # Never let filesystem curriculum_overrides disable entities belonging to DB packs.
                dom_disabled = (
                    (dom_id in db_disabled_domain_set)
                    if dom_id in db_domain_ids_loaded
                    else (dom_id in fs_disabled_domain_set)
                )
                sk_disabled = ent_disabled or dom_disabled or (dom_id in pack_domains_disabled)
                sk["pack_disabled"] = pack_disabled
                sk["disabled"] = sk_disabled
                sk["is_overridden"] = False
                sk["base_hash"] = er["content_hash"]
                db_skill_ids_loaded.add(eid)
                if sk_disabled:
                    db_disabled_skill_set.add(eid)
                if include_disabled or not sk_disabled:
                    skills_all[eid] = sk
                sk_count += 1
            elif etype == "quiz":
                q_did = str(payload.get("domain_id") or eid)
                if q_did in quizzes_all:
                    continue
                q_dom_disabled = (
                    (q_did in db_disabled_domain_set)
                    if q_did in db_domain_ids_loaded
                    else (q_did in fs_disabled_domain_set)
                )
                if ent_disabled or q_dom_disabled:
                    if not include_disabled:
                        continue
                q_copy = copy.deepcopy(payload)
                q_copy["domain_id"] = q_did
                q_copy["pack_id"] = pid
                q_copy["base_hash"] = er["content_hash"]
                if not include_disabled:
                    effective_disabled_skills = (fs_disabled_skill_set - db_skill_ids_loaded) | db_disabled_skill_set
                    if isinstance(q_copy.get("skill_checks"), list):
                        q_copy["skill_checks"] = [
                            sc
                            for sc in q_copy["skill_checks"]
                            if isinstance(sc, dict) and sc.get("skill_id") not in effective_disabled_skills
                        ]
                quizzes_all[q_did] = q_copy

        if pack_disabled:
            disabled_pack_set.add(pid)

        pack_entry: Dict[str, Any] = {
            "id": pid,
            "pack_id": pid,
            "scope": scope,
            "pack_scope": scope,
            "is_individual": is_ind,
            "owner_user_id": owner_uid,
            "name": prow["name"],
            "version": prow["version"],
            "description": prow["description"],
            "tree_id": prow["tree_id"],
            "tree_name": prow["tree_name"],
            "tree_description": prow["tree_description"],
            "ring_titles": ring_titles,
            "ring_horizon_label": prow["ring_horizon_label"],
            "metadata": metadata,
            "revision": int(prow["revision"]),
            "storage": "db",
            "default_disabled": False,
            "disabled": pack_disabled,
            "requires": packs.normalize_pack_deps(metadata.get("requires")),
            "recommends": packs.normalize_pack_deps(metadata.get("recommends")),
            "domain_count": dom_count,
            "skill_count": sk_count,
            "icon_count": icon_count,
            "icon_errors": [],
        }
        if include_disabled or not pack_disabled:
            packs_all[pid] = pack_entry

    # Filesystem curriculum_overrides must NEVER disable DB-pack domains or skills.
    disabled_domain_set: Set[str] = (fs_disabled_domain_set - db_domain_ids_loaded) | db_disabled_domain_set
    disabled_skill_set: Set[str] = (fs_disabled_skill_set - db_skill_ids_loaded) | db_disabled_skill_set

    dep_map = packs.compute_pack_dependencies(packs_all, domains_all, skills_all)
    for pid, info in dep_map.items():
        packs_all[pid]["requires"] = info["requires"]
        packs_all[pid]["recommends"] = info["recommends"]
        packs_all[pid]["required_by"] = info["required_by"]
        packs_all[pid]["recommended_by"] = info["recommended_by"]
        packs_all[pid]["missing_requires"] = info["missing_requires"]

    sorted_domains = dict(sorted(domains_all.items(), key=_domain_sort_key))
    sorted_skills = dict(sorted(skills_all.items(), key=_skill_sort_key))
    sorted_quizzes = dict(sorted(quizzes_all.items()))
    enabled_domains_for_trees = {
        did: d for did, d in sorted_domains.items() if did not in disabled_domain_set and not d.get("disabled")
    }
    trees = packs.compute_trees(packs_all, enabled_domains_for_trees)

    merged_catalog = {
        "packs": packs_all,
        "domains": sorted_domains,
        "skills": sorted_skills,
        "quizzes": sorted_quizzes,
        "icons": icons_out,
        "trees": trees,
        "disabled_pack_ids": sorted(disabled_pack_set),
        "disabled_domain_ids": sorted(disabled_domain_set),
        "disabled_skill_ids": sorted(disabled_skill_set),
        "warnings": warnings,
    }
    sub_entry = perf_cache.build_cached_catalog_entry(
        merged_catalog,
        base_skill_hashes=base_entry.get("skill_hashes"),
        base_quiz_covered=base_entry.get("quiz_covered"),
    )
    perf_cache.put_subject_catalog_entry(subject_cache_key, sub_entry)
    return perf_cache.materialize_catalog(sub_entry)


# ---------------------------------------------------------------------------
# DB Pack CRUD + Optimistic Concurrency (`409 Conflict`)
# ---------------------------------------------------------------------------


def list_db_packs(
    conn: sqlite3.Connection,
    viewer: Mapping[str, Any],
    scope: Optional[str] = None,
    owner_user_id: Optional[int] = None,
) -> List[Dict[str, Any]]:
    """List DB packs visible to `viewer` under strict authz filtering.

    `can_author_curricula` non-admins see ONLY `shared_db` packs (zero `individual` packs).
    """
    if not authz._is_active_user(viewer):
        raise ForbiddenError("Authentication required.")

    clean_scope: Optional[str] = None
    if scope is not None and str(scope).strip():
        clean_scope = str(scope).strip()
        if clean_scope not in VALID_SCOPES:
            raise ValidationError(f"scope must be one of {VALID_SCOPES}.")

    owner_filter = _parse_optional_int(owner_user_id, "owner_user_id")
    if owner_filter is not None and not authz.can_view_individual_pack(conn, viewer, owner_filter):
        raise ForbiddenError("You do not have permission to view packs for this user.")

    is_super = bool(viewer.get("is_super_admin"))
    can_read_shared = _viewer_can_read_shared_db(conn, viewer)
    # Non-admin curriculum authors with no reporting visibility see strictly shared_db packs.
    visible_subjects = authz.visible_subject_ids(conn, viewer)
    is_pure_curriculum_author = bool(
        viewer.get("can_author_curricula")
        and not is_super
        and len(visible_subjects) <= 1
    )

    with DB_LOCK:
        rows = conn.execute(
            """
            SELECT p.*, ou.display_name AS owner_name
            FROM db_packs p
            LEFT JOIN users ou ON ou.id = p.owner_user_id
            ORDER BY p.scope ASC, p.pack_id ASC
            """
        ).fetchall()
        ent_counts_rows = conn.execute(
            """
            SELECT pack_id, entity_type, COUNT(*) AS cnt
            FROM db_pack_entities
            GROUP BY pack_id, entity_type
            """
        ).fetchall()
        active_assign_rows = conn.execute(
            """
            SELECT a.*, tu.display_name AS target_user_name
            FROM curriculum_assignments a
            LEFT JOIN users tu ON tu.id = a.target_user_id
            WHERE a.revoked_at IS NULL
            ORDER BY a.id ASC
            """
        ).fetchall()

    counts_by_pack: Dict[str, Dict[str, int]] = {}
    for cr in ent_counts_rows:
        counts_by_pack.setdefault(str(cr["pack_id"]), {})[str(cr["entity_type"])] = int(cr["cnt"])

    visible_assign_counts: Dict[str, int] = {}
    for va in _filter_visible_assignments(conn, viewer, active_assign_rows):
        pid_key = str(va["pack_id"])
        visible_assign_counts[pid_key] = visible_assign_counts.get(pid_key, 0) + 1

    out: List[Dict[str, Any]] = []
    for row in rows:
        r_scope = str(row["scope"])
        r_owner = row["owner_user_id"]
        if clean_scope is not None and r_scope != clean_scope:
            continue
        if owner_filter is not None and r_owner != owner_filter:
            continue

        if r_scope == "shared_db":
            if not can_read_shared:
                continue
        else:
            if is_pure_curriculum_author:
                continue
            if r_owner is None or not authz.can_view_individual_pack(conn, viewer, int(r_owner)):
                continue

        item = _serialize_pack_row(row)
        if row["owner_name"] is not None:
            item["owner_name"] = row["owner_name"]
        c = counts_by_pack.get(row["pack_id"], {})
        item["domain_count"] = c.get("domain", 0)
        item["skill_count"] = c.get("skill", 0)
        item["quiz_count"] = c.get("quiz", 0)
        item["icon_count"] = c.get("icon", 0)
        item["active_assignment_count"] = visible_assign_counts.get(row["pack_id"], 0)
        out.append(item)
    return out


def get_db_pack(
    conn: sqlite3.Connection,
    viewer: Mapping[str, Any],
    pack_id: str,
) -> Dict[str, Any]:
    pid = str(pack_id or "").strip()
    if not pid:
        raise ValidationError("pack_id is required.")

    is_super = bool(viewer.get("is_super_admin"))
    with DB_LOCK:
        row = conn.execute("SELECT * FROM db_packs WHERE pack_id = ?", (pid,)).fetchone()
        if row is None:
            if not is_super and pid.startswith("ind-"):
                raise ForbiddenError(_IND_PACK_FORBIDDEN_MSG)
            if not _viewer_can_read_shared_db(conn, viewer) and not is_super:
                raise ForbiddenError("You do not have permission to view this curriculum pack.")
            raise NotFoundError(f"DB pack '{pid}' not found.")

        r_scope = str(row["scope"])
        r_owner = row["owner_user_id"]
        is_pure_curriculum_author = bool(
            viewer.get("can_author_curricula")
            and not is_super
            and len(authz.visible_subject_ids(conn, viewer)) <= 1
        )
        if r_scope == "individual" and is_pure_curriculum_author:
            raise ForbiddenError(_IND_PACK_FORBIDDEN_MSG)
        _require_pack_read_authz(conn, viewer, r_scope, r_owner)

        ent_rows = conn.execute(
            """
            SELECT * FROM db_pack_entities
            WHERE pack_id = ?
            ORDER BY entity_type ASC, entity_id ASC
            """,
            (pid,),
        ).fetchall()
        assign_rows = conn.execute(
            """
            SELECT a.*, tu.display_name AS target_user_name
            FROM curriculum_assignments a
            LEFT JOIN users tu ON tu.id = a.target_user_id
            WHERE a.pack_id = ? AND a.revoked_at IS NULL
            ORDER BY a.id ASC
            """,
            (pid,),
        ).fetchall()

    return _serialize_pack_row(
        row,
        entities=[_serialize_entity_row(er) for er in ent_rows],
        assignments=_filter_visible_assignments(conn, viewer, assign_rows),
    )


def create_db_pack(
    conn: sqlite3.Connection,
    actor: Mapping[str, Any],
    payload: Mapping[str, Any],
    packs_dir: Optional[Union[str, Path]] = None,
) -> Dict[str, Any]:
    if not isinstance(payload, Mapping):
        raise ValidationError("Request payload must be an object.")
    scope = str(payload.get("scope") or "shared_db").strip()
    if scope not in VALID_SCOPES:
        raise ValidationError(f"scope must be one of {VALID_SCOPES}.")

    owner_user_id = _parse_optional_int(payload.get("owner_user_id"), "owner_user_id")
    if scope == "individual":
        if owner_user_id is None:
            raise ValidationError("owner_user_id is required for individual packs.")
        _require_pack_write_authz(conn, actor, scope, owner_user_id)
    else:
        if owner_user_id is not None:
            raise ValidationError("shared_db packs cannot set owner_user_id.")
        _require_pack_write_authz(conn, actor, scope, None)

    name = str(payload.get("name") or "").strip()
    if not name:
        raise ValidationError("name is required.")
    version = str(payload.get("version") or "1.0.0").strip() or "1.0.0"
    description = str(payload.get("description") or "").strip()

    raw_pack_id = str(payload.get("pack_id") or payload.get("id") or "").strip().lower()
    if scope == "individual":
        owner_prefix = f"ind-u{owner_user_id}-"
        if not raw_pack_id:
            pack_id = f"{owner_prefix}{_slugify(name, 28)}-{secrets.token_hex(3)}"
        elif raw_pack_id.startswith(owner_prefix):
            pack_id = raw_pack_id
        elif raw_pack_id.startswith("ind-"):
            raise ValidationError(
                f"Individual pack_id for user {owner_user_id} must start with '{owner_prefix}'."
            )
        else:
            pack_id = f"{owner_prefix}{raw_pack_id}"
    else:
        if not raw_pack_id:
            pack_id = _slugify(name, 48)
        else:
            pack_id = raw_pack_id
        if pack_id.startswith("ind-"):
            raise ValidationError("shared_db pack_id cannot use the reserved 'ind-' prefix.")
        if pack_id == "local-custom":
            raise ValidationError("pack_id 'local-custom' is reserved.")

    if not _PACK_ID_RE.match(pack_id):
        raise ValidationError("pack_id must match ^[a-z0-9][a-z0-9_-]{0,63}$.")

    # Prevent DB packs from shadowing any existing filesystem pack ID.
    fs_cat = packs.load_catalog(conn, packs_dir=packs_dir, include_disabled=True)
    if pack_id in (fs_cat.get("packs") or {}):
        raise ConflictError(f"Pack '{pack_id}' collides with an existing filesystem pack.")

    tree_id = str(payload.get("tree_id") or pack_id).strip()
    tree_name = str(payload.get("tree_name") or name).strip()
    tree_description = str(payload.get("tree_description") or description).strip()
    ring_titles = _normalize_ring_titles(payload.get("ring_titles"))
    ring_horizon_label = str(payload.get("ring_horizon_label") or "").strip()
    metadata = payload.get("metadata") if isinstance(payload.get("metadata"), dict) else {}
    disabled = 1 if bool(payload.get("disabled", False)) else 0
    assign_to = str(payload.get("assign_to") or ("owner" if scope == "individual" else "none")).strip().lower()

    now = utc_now_iso()
    actor_id = int(actor["id"])
    with DB_LOCK:
        try:
            with conn:
                conn.execute(
                    """
                    INSERT INTO db_packs (
                      pack_id, scope, owner_user_id, name, version, description,
                      tree_id, tree_name, tree_description, ring_titles_json,
                      ring_horizon_label, metadata_json, revision, disabled,
                      created_by, updated_by, created_at, updated_at
                    )
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 1, ?, ?, ?, ?, ?)
                    """,
                    (
                        pack_id,
                        scope,
                        owner_user_id,
                        name,
                        version,
                        description,
                        tree_id,
                        tree_name,
                        tree_description,
                        json.dumps(ring_titles, sort_keys=True, separators=(",", ":")),
                        ring_horizon_label,
                        json.dumps(metadata, sort_keys=True, separators=(",", ":")),
                        disabled,
                        actor_id,
                        actor_id,
                        now,
                        now,
                    ),
                )
                if scope == "individual" and owner_user_id is not None:
                    conn.execute(
                        """
                        INSERT INTO curriculum_assignments
                          (pack_id, target_type, target_user_id, assigned_by, created_at, revoked_at)
                        VALUES (?, 'user', ?, ?, ?, NULL)
                        """,
                        (pack_id, owner_user_id, actor_id, now),
                    )
                elif scope == "shared_db" and assign_to == "org":
                    conn.execute(
                        """
                        INSERT INTO curriculum_assignments
                          (pack_id, target_type, target_user_id, assigned_by, created_at, revoked_at)
                        VALUES (?, 'org', NULL, ?, ?, NULL)
                        """,
                        (pack_id, actor_id, now),
                    )
                record_security_event(
                    conn,
                    "db_pack_created",
                    actor_id=actor_id,
                    subject_id=owner_user_id,
                    meta={"pack_id": pack_id, "scope": scope},
                )
        except DB_INTEGRITY_ERRORS as exc:
            raise ConflictError(f"DB pack '{pack_id}' already exists.") from exc

    perf_cache.bump_catalog(conn)
    return get_db_pack(conn, actor, pack_id)


def update_db_pack(
    conn: sqlite3.Connection,
    actor: Mapping[str, Any],
    pack_id: str,
    payload: Mapping[str, Any],
    expected_revision: Any,
) -> Dict[str, Any]:
    pid = str(pack_id or "").strip()
    if not pid:
        raise ValidationError("pack_id is required.")
    if not isinstance(payload, Mapping):
        raise ValidationError("Request payload must be an object.")
    exp_rev = _parse_expected_revision(expected_revision, required=True)
    assert exp_rev is not None

    now = utc_now_iso()
    actor_id = int(actor["id"])
    is_super = bool(actor.get("is_super_admin"))
    with DB_LOCK:
        row = conn.execute("SELECT * FROM db_packs WHERE pack_id = ?", (pid,)).fetchone()
        if row is None:
            if not is_super and pid.startswith("ind-"):
                raise ForbiddenError(_IND_PACK_FORBIDDEN_MSG)
            if not authz.can_manage_curriculum(actor) and not get_descendant_ids(conn, actor_id):
                raise ForbiddenError("You do not have permission to modify this curriculum pack.")
            raise NotFoundError(f"DB pack '{pid}' not found.")

        r_scope = str(row["scope"])
        if r_scope == "individual" and not is_super:
            if row["owner_user_id"] is None or not authz.can_author_individual_pack(
                conn, actor, int(row["owner_user_id"])
            ):
                raise ForbiddenError(_IND_PACK_FORBIDDEN_MSG)
        else:
            _require_pack_write_authz(conn, actor, r_scope, row["owner_user_id"])

        cur_rev = int(row["revision"])
        if cur_rev != exp_rev:
            raise RevisionConflictError(
                f"Pack '{pid}' has changed (expected revision {exp_rev}, current revision {cur_rev}).",
                current_revision=cur_rev,
            )

        name = str(payload.get("name", row["name"]) or "").strip()
        if not name:
            raise ValidationError("name cannot be empty.")
        version = str(payload.get("version", row["version"]) or "").strip() or "1.0.0"
        description = str(payload.get("description", row["description"]) or "").strip()
        tree_id = str(payload.get("tree_id", row["tree_id"]) or "").strip()
        tree_name = str(payload.get("tree_name", row["tree_name"]) or "").strip()
        if not tree_id or not tree_name:
            raise ValidationError("tree_id and tree_name cannot be empty.")
        tree_description = str(payload.get("tree_description", row["tree_description"]) or "").strip()
        ring_titles = (
            _normalize_ring_titles(payload["ring_titles"])
            if "ring_titles" in payload
            else _parse_json_dict(row["ring_titles_json"])
        )
        ring_horizon_label = str(
            payload.get("ring_horizon_label", row["ring_horizon_label"]) or ""
        ).strip()
        metadata = (
            payload["metadata"]
            if "metadata" in payload and isinstance(payload["metadata"], dict)
            else _parse_json_dict(row["metadata_json"])
        )
        disabled = int(bool(payload["disabled"])) if "disabled" in payload else int(row["disabled"])

        with conn:
            cur = conn.execute(
                """
                UPDATE db_packs
                SET name = ?, version = ?, description = ?, tree_id = ?, tree_name = ?,
                    tree_description = ?, ring_titles_json = ?, ring_horizon_label = ?,
                    metadata_json = ?, disabled = ?, revision = revision + 1,
                    updated_by = ?, updated_at = ?
                WHERE pack_id = ? AND revision = ?
                """,
                (
                    name,
                    version,
                    description,
                    tree_id,
                    tree_name,
                    tree_description,
                    json.dumps(ring_titles, sort_keys=True, separators=(",", ":")),
                    ring_horizon_label,
                    json.dumps(metadata, sort_keys=True, separators=(",", ":")),
                    disabled,
                    actor_id,
                    now,
                    pid,
                    exp_rev,
                ),
            )
            if cur.rowcount == 0:
                fresh = conn.execute("SELECT revision FROM db_packs WHERE pack_id = ?", (pid,)).fetchone()
                fresh_rev = int(fresh["revision"]) if fresh is not None else cur_rev
                raise RevisionConflictError(
                    f"Pack '{pid}' was concurrently updated.", current_revision=fresh_rev
                )
            record_security_event(
                conn,
                "db_pack_updated",
                actor_id=actor_id,
                subject_id=row["owner_user_id"],
                meta={"pack_id": pid, "revision": exp_rev + 1},
            )

    perf_cache.bump_catalog(conn)
    return get_db_pack(conn, actor, pid)


def delete_db_pack(
    conn: sqlite3.Connection,
    actor: Mapping[str, Any],
    pack_id: str,
    expected_revision: Any = None,
) -> Dict[str, Any]:
    pid = str(pack_id or "").strip()
    if not pid:
        raise ValidationError("pack_id is required.")
    exp_rev = _parse_expected_revision(expected_revision, required=True)
    assert exp_rev is not None
    actor_id = int(actor["id"])
    is_super = bool(actor.get("is_super_admin"))

    with DB_LOCK:
        row = conn.execute("SELECT * FROM db_packs WHERE pack_id = ?", (pid,)).fetchone()
        if row is None:
            if not is_super and pid.startswith("ind-"):
                raise ForbiddenError(_IND_PACK_FORBIDDEN_MSG)
            if not authz.can_manage_curriculum(actor) and not get_descendant_ids(conn, actor_id):
                raise ForbiddenError("You do not have permission to delete this curriculum pack.")
            raise NotFoundError(f"DB pack '{pid}' not found.")

        r_scope = str(row["scope"])
        if r_scope == "individual" and not is_super:
            if row["owner_user_id"] is None or not authz.can_author_individual_pack(
                conn, actor, int(row["owner_user_id"])
            ):
                raise ForbiddenError(_IND_PACK_FORBIDDEN_MSG)
        else:
            _require_pack_write_authz(conn, actor, r_scope, row["owner_user_id"])

        cur_rev = int(row["revision"])
        if cur_rev != exp_rev:
            raise RevisionConflictError(
                f"Pack '{pid}' has changed (expected revision {exp_rev}, current revision {cur_rev}).",
                current_revision=cur_rev,
            )

        with conn:
            cur = conn.execute(
                "DELETE FROM db_packs WHERE pack_id = ? AND revision = ?",
                (pid, exp_rev),
            )
            if cur.rowcount == 0:
                fresh = conn.execute(
                    "SELECT revision FROM db_packs WHERE pack_id = ?", (pid,)
                ).fetchone()
                fresh_rev = int(fresh["revision"]) if fresh is not None else cur_rev
                raise RevisionConflictError(
                    f"Pack '{pid}' was concurrently updated.", current_revision=fresh_rev
                )
            record_security_event(
                conn,
                "db_pack_deleted",
                actor_id=actor_id,
                subject_id=row["owner_user_id"],
                meta={"pack_id": pid, "scope": r_scope},
            )

    perf_cache.bump_catalog(conn)
    return {"ok": True, "pack_id": pid}


def _validate_and_clean_domain_payload(
    entity_id: str, payload: Any, scope: str
) -> Tuple[Dict[str, Any], List[str]]:
    errors: List[str] = []
    if not _DOMAIN_ID_RE.match(entity_id):
        errors.append(f"domain '{entity_id}': id must match ^[a-z0-9][a-z0-9_-]{{0,63}}$.")
    if scope == "individual" and not entity_id.startswith("ind-"):
        errors.append(f"domain '{entity_id}': individual pack domains must start with 'ind-'.")
    elif scope == "shared_db" and entity_id.startswith("ind-"):
        errors.append(f"domain '{entity_id}': shared_db pack domains cannot use the reserved 'ind-' prefix.")
    if not isinstance(payload, dict):
        return {}, errors + [f"domain '{entity_id}': payload must be an object."]

    dom = copy.deepcopy(payload)
    dom["id"] = entity_id
    for req in ("name", "short_name", "description"):
        if not isinstance(dom.get(req), str) or not dom[req].strip():
            errors.append(f"domain '{entity_id}': missing or empty required field '{req}'.")
    ring = dom.get("ring")
    if isinstance(ring, bool) or not isinstance(ring, int) or not (graph.MIN_RING <= ring <= graph.MAX_RING):
        errors.append(f"domain '{entity_id}': 'ring' must be an integer between {graph.MIN_RING} and {graph.MAX_RING}.")
    order = dom.get("order")
    if isinstance(order, bool) or not isinstance(order, (int, float)):
        errors.append(f"domain '{entity_id}': 'order' must be a number.")
    return dom, errors


def _validate_and_clean_skill_payload(
    entity_id: str,
    payload: Any,
    scope: str,
    warnings: Optional[List[str]] = None,
) -> Tuple[Dict[str, Any], List[str]]:
    errors: List[str] = []
    if not _SKILL_ID_RE.match(entity_id):
        errors.append(f"skill '{entity_id}': id must be '<domain>.<slug>' using lowercase letters, digits, '_', or '-'.")
    if scope == "individual" and not entity_id.startswith("ind-"):
        errors.append(f"skill '{entity_id}': individual pack skills must start with 'ind-'.")
    elif scope == "shared_db" and entity_id.startswith("ind-"):
        errors.append(f"skill '{entity_id}': shared_db pack skills cannot use the reserved 'ind-' prefix.")
    if not isinstance(payload, dict):
        return {}, errors + [f"skill '{entity_id}': payload must be an object."]

    sk = copy.deepcopy(payload)
    sk["id"] = entity_id
    for req in ("domain_id", "name", "summary"):
        if not isinstance(sk.get(req), str) or not sk[req].strip():
            errors.append(f"skill '{entity_id}': missing or empty required field '{req}'.")
    dom_id_val = sk.get("domain_id")
    if isinstance(dom_id_val, str) and dom_id_val.strip():
        clean_dom_id = dom_id_val.strip()
        if scope == "individual" and not clean_dom_id.startswith("ind-"):
            errors.append(f"skill '{entity_id}': individual pack skill domain_id must start with 'ind-'.")
        elif scope == "shared_db" and clean_dom_id.startswith("ind-"):
            errors.append(f"skill '{entity_id}': shared_db pack skill domain_id cannot use the reserved 'ind-' prefix.")
        if not entity_id.startswith(f"{clean_dom_id}."):
            errors.append(
                f"skill '{entity_id}': skill id must start with '<domain_id>.' (expected prefix '{clean_dom_id}.')."
            )

    order = sk.get("order")
    if isinstance(order, bool) or not isinstance(order, (int, float)):
        errors.append(f"skill '{entity_id}': 'order' must be a number.")

    if "skill_type" not in sk or sk["skill_type"] is None:
        sk["skill_type"] = "capability"
    errors.extend(graph.validate_skill_type(sk.get("skill_type"), f"skill '{entity_id}'"))
    errors.extend(graph.validate_skill_resources(sk.get("resources"), f"skill '{entity_id}'"))
    errors.extend(graph.validate_work_context(sk.get("work_context"), f"skill '{entity_id}'"))
    errors.extend(graph.validate_peer_mentorable(sk.get("peer_mentorable"), f"skill '{entity_id}'"))
    errors.extend(graph.validate_experience_level(sk.get("experience_level"), f"skill '{entity_id}'"))

    if scope == "individual":
        if sk.get("peer_mentorable") is True and warnings is not None:
            warnings.append(f"skill '{entity_id}': peer_mentorable forced to false on individual pack.")
        sk["peer_mentorable"] = False
    elif "peer_mentorable" not in sk or sk["peer_mentorable"] is None:
        sk["peer_mentorable"] = True

    if "resources" not in sk or sk["resources"] is None:
        sk["resources"] = []
    if "work_context" not in sk or sk["work_context"] is None:
        sk["work_context"] = []

    scale = sk.get("scale")
    if not isinstance(scale, dict):
        errors.append(f"skill '{entity_id}': missing or invalid 'scale' object.")
    else:
        keys = set(scale.keys())
        if keys != {"2.0", "3.0", "4.0"}:
            errors.append(f"skill '{entity_id}': scale keys must be exactly ['2.0', '3.0', '4.0'].")
        for lvl in ("2.0", "3.0", "4.0"):
            lvl_obj = scale.get(lvl)
            if not isinstance(lvl_obj, dict):
                errors.append(f"skill '{entity_id}': scale['{lvl}'] must be an object.")
                continue
            if not isinstance(lvl_obj.get("label"), str) or not lvl_obj["label"].strip():
                errors.append(f"skill '{entity_id}': scale['{lvl}'].label must be a non-empty string.")
            crit = lvl_obj.get("criteria")
            if not isinstance(crit, list) or len(crit) == 0:
                errors.append(f"skill '{entity_id}': scale['{lvl}'].criteria must be a non-empty list.")
            else:
                for idx, c in enumerate(crit):
                    if not isinstance(c, str) or not c.strip():
                        errors.append(
                            f"skill '{entity_id}': scale['{lvl}'].criteria[{idx}] must be a non-empty string."
                        )
    return sk, errors


def _validate_and_clean_icon_payload(entity_id: str, payload: Any) -> Tuple[Dict[str, Any], List[str]]:
    icon_key = icons.normalize_icon_name(entity_id)
    if not icons.is_valid_icon_name(icon_key):
        return {}, [f"icon '{entity_id}': invalid icon name."]
    raw_svg: Optional[str] = None
    if isinstance(payload, str):
        raw_svg = payload
    elif isinstance(payload, dict) and isinstance(payload.get("svg"), str):
        raw_svg = payload["svg"]
    else:
        return {}, [f"icon '{entity_id}': payload must be an SVG string or {{'svg': '...'}}."]
    try:
        sanitized = icons.parse_svg_icon_text(raw_svg, label=f"{icon_key}.svg")
    except ValueError as exc:
        return {}, [f"icon '{entity_id}': {exc}"]
    return sanitized, []


def upsert_db_pack_entity(
    conn: sqlite3.Connection,
    actor: Mapping[str, Any],
    pack_id: str,
    entity_type: str,
    entity_id: str,
    payload: Any,
    expected_revision: Any,
    disabled: bool = False,
    packs_dir: Optional[Union[str, Path]] = None,
) -> Dict[str, Any]:
    pid = str(pack_id or "").strip()
    etype = str(entity_type or "").strip()
    eid = str(entity_id or "").strip()
    if not pid:
        raise ValidationError("pack_id is required.")
    if etype not in VALID_ENTITY_TYPES:
        raise ValidationError(f"entity_type must be one of {VALID_ENTITY_TYPES}.")
    if not eid:
        raise ValidationError("entity_id is required.")
    exp_rev = _parse_expected_revision(expected_revision, required=True)
    assert exp_rev is not None

    actor_id = int(actor["id"])
    is_super = bool(actor.get("is_super_admin"))
    now = utc_now_iso()

    def _assemble_validation_domains_skills(
        pack_scope: str, owner_id: Optional[int]
    ) -> Tuple[Dict[str, Dict[str, Any]], Dict[str, Dict[str, Any]]]:
        base_cat = (
            catalog_for(conn, int(owner_id), packs_dir=packs_dir, include_disabled=True)
            if pack_scope == "individual" and owner_id is not None
            else packs.load_catalog(conn, packs_dir=packs_dir, include_disabled=True)
        )
        doms: Dict[str, Dict[str, Any]] = dict(base_cat.get("domains") or {})
        sks: Dict[str, Dict[str, Any]] = dict(base_cat.get("skills") or {})
        if pack_scope == "shared_db":
            _, other_doms, other_sks, _ = _load_other_shared_db_entities(conn, exclude_pack_id=pid)
            doms.update(other_doms)
            sks.update(other_sks)
        existing_ents = conn.execute(
            "SELECT entity_type, entity_id, payload_json FROM db_pack_entities WHERE pack_id = ?",
            (pid,),
        ).fetchall()
        for er in existing_ents:
            ep = _parse_json_dict(er["payload_json"])
            ep["pack_id"] = pid
            if er["entity_type"] == "domain":
                ep["id"] = str(er["entity_id"])
                doms[str(er["entity_id"])] = ep
            elif er["entity_type"] == "skill":
                ep["id"] = str(er["entity_id"])
                sks[str(er["entity_id"])] = ep
        return doms, sks

    with DB_LOCK:
        row = conn.execute("SELECT * FROM db_packs WHERE pack_id = ?", (pid,)).fetchone()
        if row is None:
            if not is_super and pid.startswith("ind-"):
                raise ForbiddenError(_IND_PACK_FORBIDDEN_MSG)
            if not authz.can_manage_curriculum(actor) and not get_descendant_ids(conn, actor_id):
                raise ForbiddenError("You do not have permission to modify this curriculum pack.")
            raise NotFoundError(f"DB pack '{pid}' not found.")

        scope = str(row["scope"])
        owner_uid = row["owner_user_id"]
        if scope == "individual" and not is_super:
            if owner_uid is None or not authz.can_author_individual_pack(conn, actor, int(owner_uid)):
                raise ForbiddenError(_IND_PACK_FORBIDDEN_MSG)
        else:
            _require_pack_write_authz(conn, actor, scope, owner_uid)

        cur_rev = int(row["revision"])
        if cur_rev != exp_rev:
            raise RevisionConflictError(
                f"Pack '{pid}' has changed (expected revision {exp_rev}, current revision {cur_rev}).",
                current_revision=cur_rev,
            )

        if etype == "domain":
            clean_payload, errs = _validate_and_clean_domain_payload(eid, payload, scope)
            if errs:
                raise ValidationError("; ".join(errs))
            doms, sks = _assemble_validation_domains_skills(scope, owner_uid)
            if eid in doms and doms[eid].get("pack_id") != pid:
                raise ValidationError(
                    f"domain '{eid}': collides with an existing domain in pack '{doms[eid].get('pack_id')}'."
                )
            cand_dom = copy.deepcopy(clean_payload)
            cand_dom["pack_id"] = pid
            doms[eid] = cand_dom
            rule_errs = graph.validate_unlock_rules(
                clean_payload.get("unlock_rules"), f"domain '{eid}'", doms, sks
            )
            if rule_errs:
                raise ValidationError("; ".join(rule_errs))
            cycles = graph.detect_cycles({"domains": doms, "skills": sks})
            if cycles:
                raise ValidationError(f"dependency cycle detected: {' -> '.join(cycles[0])}")
            content_hash = packs.compute_content_hash(clean_payload)
        elif etype == "skill":
            clean_payload, errs = _validate_and_clean_skill_payload(eid, payload, scope)
            if errs:
                raise ValidationError("; ".join(errs))
            doms, sks = _assemble_validation_domains_skills(scope, owner_uid)
            if eid in sks and sks[eid].get("pack_id") != pid:
                raise ValidationError(
                    f"skill '{eid}': collides with an existing skill in pack '{sks[eid].get('pack_id')}'."
                )
            dom_id = str(clean_payload.get("domain_id") or "")
            if dom_id not in doms:
                raise ValidationError(f"skill '{eid}': domain '{dom_id}' not found.")
            cand_sk = copy.deepcopy(clean_payload)
            cand_sk["pack_id"] = pid
            sks[eid] = cand_sk
            rule_errs = graph.validate_unlock_rules(
                clean_payload.get("unlock_rules"), f"skill '{eid}'", doms, sks
            )
            if rule_errs:
                raise ValidationError("; ".join(rule_errs))
            cycles = graph.detect_cycles({"domains": doms, "skills": sks})
            if cycles:
                raise ValidationError(f"dependency cycle detected: {' -> '.join(cycles[0])}")
            content_hash = packs.compute_skill_hash(clean_payload)
        elif etype == "icon":
            clean_payload, errs = _validate_and_clean_icon_payload(eid, payload)
            if errs:
                raise ValidationError("; ".join(errs))
            eid = icons.normalize_icon_name(eid)
            content_hash = packs.compute_content_hash(clean_payload)
        else:  # quiz
            if not isinstance(payload, dict):
                raise ValidationError("Quiz payload must be an object.")
            if scope == "individual" and not eid.startswith("ind-"):
                raise ValidationError("Quizzes in individual packs must target an 'ind-' domain ID.")
            if scope == "shared_db" and eid.startswith("ind-"):
                raise ValidationError("Quizzes in shared_db packs cannot use the reserved 'ind-' prefix.")
            clean_payload = copy.deepcopy(payload)
            clean_payload["domain_id"] = eid
            doms, sks = _assemble_validation_domains_skills(scope, owner_uid)
            q_errs: List[str] = []
            if eid not in doms:
                q_errs.append(f"quiz '{eid}': domain '{eid}' not found.")
            elif doms[eid].get("pack_id") != pid:
                q_errs.append(
                    f"quiz '{eid}': domain '{eid}' belongs to another pack ('{doms[eid].get('pack_id')}')."
                )
            if scope == "shared_db":
                _, _, _, other_quizzes = _load_other_shared_db_entities(conn, exclude_pack_id=pid)
                if eid in other_quizzes:
                    q_errs.append(
                        f"quiz '{eid}': collides with an existing quiz in pack '{other_quizzes[eid].get('pack_id')}'."
                    )
            graph.validate_quiz_v2(
                eid, eid, clean_payload, doms, sks, set(), q_errs, allow_partial_coverage=True
            )
            if q_errs:
                raise ValidationError("; ".join(q_errs))
            content_hash = packs.compute_content_hash(clean_payload)

        with conn:
            cur = conn.execute(
                """
                UPDATE db_packs
                SET revision = revision + 1, updated_by = ?, updated_at = ?
                WHERE pack_id = ? AND revision = ?
                """,
                (actor_id, now, pid, exp_rev),
            )
            if cur.rowcount == 0:
                fresh = conn.execute("SELECT revision FROM db_packs WHERE pack_id = ?", (pid,)).fetchone()
                fresh_rev = int(fresh["revision"]) if fresh is not None else cur_rev
                raise RevisionConflictError(
                    f"Pack '{pid}' was concurrently updated.", current_revision=fresh_rev
                )
            conn.execute(
                """
                INSERT INTO db_pack_entities
                  (pack_id, entity_type, entity_id, payload_json, content_hash, disabled, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(pack_id, entity_type, entity_id) DO UPDATE SET
                  payload_json = excluded.payload_json,
                  content_hash = excluded.content_hash,
                  disabled = excluded.disabled,
                  updated_at = excluded.updated_at
                """,
                (
                    pid,
                    etype,
                    eid,
                    json.dumps(clean_payload, ensure_ascii=False),
                    content_hash,
                    1 if disabled else 0,
                    now,
                ),
            )
            record_security_event(
                conn,
                "db_pack_entity_upserted",
                actor_id=actor_id,
                subject_id=owner_uid,
                meta={"pack_id": pid, "entity_type": etype, "entity_id": eid, "revision": exp_rev + 1},
            )

    perf_cache.bump_catalog(conn)
    return {
        "pack_id": pid,
        "entity_type": etype,
        "entity_id": eid,
        "revision": exp_rev + 1,
        "content_hash": content_hash,
        "disabled": bool(disabled),
        "payload": clean_payload,
    }


def clone_skill_to_individual_pack(
    conn: sqlite3.Connection,
    actor: Mapping[str, Any],
    owner_user_id: int,
    source_skill_id: str,
    pack_id: Optional[str] = None,
    overrides: Optional[Mapping[str, Any]] = None,
    expected_revision: Any = None,
    packs_dir: Optional[Union[str, Path]] = None,
) -> Dict[str, Any]:
    """Clone a skill into an immutable `ind-*` ID inside an individual DB pack (`peer_mentorable: false`).

    Never mutates the source skill.
    """
    oid = _parse_optional_int(owner_user_id, "owner_user_id")
    if oid is None:
        raise ValidationError("owner_user_id is required.")
    if not authz.can_author_individual_pack(conn, actor, oid):
        raise ForbiddenError("You do not have permission to author an individual track for this user.")

    src_sid = str(source_skill_id or "").strip()
    if not src_sid:
        raise ValidationError("source_skill_id is required.")

    owner_cat = catalog_for(conn, oid, packs_dir=packs_dir, include_disabled=False)
    src_skill = (owner_cat.get("skills") or {}).get(src_sid)
    if not isinstance(src_skill, dict):
        raise NotFoundError(f"Source skill '{src_sid}' not found.")
    src_dom_id = str(src_skill.get("domain_id") or "")
    src_dom = (owner_cat.get("domains") or {}).get(src_dom_id) or {}

    if overrides is not None and not isinstance(overrides, Mapping):
        raise ValidationError("overrides must be an object.")

    actor_id = int(actor["id"])
    is_super = bool(actor.get("is_super_admin"))
    now = utc_now_iso()
    explicit_pack_id = str(pack_id).strip() if pack_id is not None and str(pack_id).strip() else None
    exp_rev = _parse_expected_revision(expected_revision, required=bool(explicit_pack_id))

    with DB_LOCK:
        target_pack_row: Optional[sqlite3.Row] = None
        if explicit_pack_id:
            pid = explicit_pack_id
            target_pack_row = conn.execute(
                "SELECT * FROM db_packs WHERE pack_id = ?", (pid,)
            ).fetchone()
            if target_pack_row is None:
                if not is_super and pid.startswith("ind-"):
                    raise ForbiddenError(_IND_PACK_FORBIDDEN_MSG)
                raise NotFoundError(f"Individual DB pack '{pid}' not found.")
            if str(target_pack_row["scope"]) != "individual" or target_pack_row["owner_user_id"] != oid:
                raise ForbiddenError(_IND_PACK_FORBIDDEN_MSG)
            if int(target_pack_row["revision"]) != exp_rev:
                raise RevisionConflictError(
                    f"Pack '{pid}' has changed (expected revision {exp_rev}, current revision {target_pack_row['revision']}).",
                    current_revision=int(target_pack_row["revision"]),
                )
        else:
            target_pack_row = conn.execute(
                """
                SELECT * FROM db_packs
                WHERE scope = 'individual' AND owner_user_id = ? AND disabled = 0
                ORDER BY created_at ASC, pack_id ASC
                LIMIT 1
                """,
                (oid,),
            ).fetchone()

        if target_pack_row is None:
            pid = f"ind-u{oid}-track"
            owner_row = conn.execute("SELECT display_name FROM users WHERE id = ?", (oid,)).fetchone()
            owner_name = str(owner_row["display_name"]) if owner_row else f"Member {oid}"
            tree_id = pid
            tree_name = f"{owner_name} — Individual Track"
            created_new_pack = True
            base_rev = 0
        else:
            pid = str(target_pack_row["pack_id"])
            created_new_pack = False
            base_rev = int(target_pack_row["revision"])
            if exp_rev is not None and base_rev != exp_rev:
                raise RevisionConflictError(
                    f"Pack '{pid}' has changed (expected revision {exp_rev}, current revision {base_rev}).",
                    current_revision=base_rev,
                )

        # Build immutable ind-u{oid}-... domain ID and skill ID
        dom_prefix = f"ind-u{oid}-"
        if src_dom_id.startswith(dom_prefix):
            cloned_dom_id = src_dom_id[:64]
        else:
            cloned_dom_id = f"{dom_prefix}{_slugify(src_dom_id, 64 - len(dom_prefix))}"

        src_slug = src_sid.split(".", 1)[-1]
        short_hex = secrets.token_hex(3)
        cloned_slug = f"{_slugify(src_slug, 56)}-{short_hex}"
        cloned_skill_id = f"{cloned_dom_id}.{cloned_slug}"

        # Prepare domain payload (reuse existing if already in this pack)
        existing_dom_ent = (
            conn.execute(
                """
                SELECT payload_json FROM db_pack_entities
                WHERE pack_id = ? AND entity_type = 'domain' AND entity_id = ?
                """,
                (pid, cloned_dom_id),
            ).fetchone()
            if not created_new_pack
            else None
        )
        if existing_dom_ent is not None:
            dom_payload = _parse_json_dict(existing_dom_ent["payload_json"])
        else:
            dom_payload = {
                "id": cloned_dom_id,
                "name": str(src_dom.get("name") or cloned_dom_id),
                "short_name": str(src_dom.get("short_name") or src_dom.get("name") or cloned_dom_id),
                "ring": int(src_dom.get("ring") or 1),
                "order": int(src_dom.get("order") or 1),
                "icon": str(src_dom.get("icon") or "circle"),
                "accent_hint": str(src_dom.get("accent_hint") or "#1F8A88"),
                "description": str(src_dom.get("description") or "Tailored individual track domain."),
                "unlock_rules": None,
            }
            dom_payload, dom_errs = _validate_and_clean_domain_payload(cloned_dom_id, dom_payload, "individual")
            if dom_errs:
                raise ValidationError("; ".join(dom_errs))

        # Prepare cloned skill payload (never mutating src_skill)
        skill_payload: Dict[str, Any] = {
            "id": cloned_skill_id,
            "domain_id": cloned_dom_id,
            "name": copy.deepcopy(src_skill.get("name")),
            "summary": copy.deepcopy(src_skill.get("summary")),
            "order": copy.deepcopy(src_skill.get("order", 1)),
            "skill_type": copy.deepcopy(src_skill.get("skill_type", "capability")),
            "scale": copy.deepcopy(src_skill.get("scale")),
            "resources": copy.deepcopy(src_skill.get("resources") or []),
            "work_context": copy.deepcopy(src_skill.get("work_context") or []),
            "unlock_rules": copy.deepcopy(src_skill.get("unlock_rules")),
        }
        if src_skill.get("experience_level") is not None:
            skill_payload["experience_level"] = src_skill["experience_level"]

        if overrides:
            for k, v in overrides.items():
                if k in _ALLOWED_CLONE_OVERRIDE_KEYS:
                    skill_payload[k] = copy.deepcopy(v)

        skill_payload["id"] = cloned_skill_id
        skill_payload["domain_id"] = cloned_dom_id
        skill_payload["peer_mentorable"] = False
        skill_payload["cloned_from_skill_id"] = src_sid

        clean_skill, sk_errs = _validate_and_clean_skill_payload(
            cloned_skill_id, skill_payload, "individual"
        )
        if sk_errs:
            raise ValidationError("; ".join(sk_errs))
        clean_skill["cloned_from_skill_id"] = src_sid
        clean_skill["peer_mentorable"] = False

        # Validate unlock_rules schema & DAG acyclicity against owner's full assembled catalog.
        owner_cat_full = catalog_for(conn, oid, packs_dir=packs_dir, include_disabled=True)
        val_doms: Dict[str, Dict[str, Any]] = dict(owner_cat_full.get("domains") or {})
        val_sks: Dict[str, Dict[str, Any]] = dict(owner_cat_full.get("skills") or {})
        val_doms[cloned_dom_id] = copy.deepcopy(dom_payload)
        val_doms[cloned_dom_id]["pack_id"] = pid
        val_sks[cloned_skill_id] = copy.deepcopy(clean_skill)
        val_sks[cloned_skill_id]["pack_id"] = pid
        rule_errs = graph.validate_unlock_rules(
            clean_skill.get("unlock_rules"), f"skill '{cloned_skill_id}'", val_doms, val_sks
        )
        if rule_errs:
            raise ValidationError("; ".join(rule_errs))
        cycles = graph.detect_cycles({"domains": val_doms, "skills": val_sks})
        if cycles:
            raise ValidationError(f"dependency cycle detected: {' -> '.join(cycles[0])}")

        dom_hash = packs.compute_content_hash(dom_payload)
        sk_hash = packs.compute_skill_hash(clean_skill)

        with conn:
            if created_new_pack:
                conn.execute(
                    """
                    INSERT INTO db_packs (
                      pack_id, scope, owner_user_id, name, version, description,
                      tree_id, tree_name, tree_description, ring_titles_json,
                      ring_horizon_label, metadata_json, revision, disabled,
                      created_by, updated_by, created_at, updated_at
                    )
                    VALUES (?, 'individual', ?, ?, '1.0.0', ?, ?, ?, ?, '{}', '', '{}', 1, 0, ?, ?, ?, ?)
                    """,
                    (
                        pid,
                        oid,
                        tree_name,
                        "Tailored individual development track.",
                        tree_id,
                        tree_name,
                        "Tailored individual development track.",
                        actor_id,
                        actor_id,
                        now,
                        now,
                    ),
                )
                conn.execute(
                    """
                    INSERT INTO curriculum_assignments
                      (pack_id, target_type, target_user_id, assigned_by, created_at, revoked_at)
                    VALUES (?, 'user', ?, ?, ?, NULL)
                    """,
                    (pid, oid, actor_id, now),
                )
                new_rev = 1
            else:
                cur = conn.execute(
                    """
                    UPDATE db_packs
                    SET revision = revision + 1, updated_by = ?, updated_at = ?
                    WHERE pack_id = ? AND revision = ?
                    """,
                    (actor_id, now, pid, base_rev),
                )
                if cur.rowcount == 0:
                    fresh = conn.execute("SELECT revision FROM db_packs WHERE pack_id = ?", (pid,)).fetchone()
                    fresh_rev = int(fresh["revision"]) if fresh is not None else base_rev
                    raise RevisionConflictError(
                        f"Pack '{pid}' was concurrently updated.", current_revision=fresh_rev
                    )
                new_rev = base_rev + 1

            if existing_dom_ent is None:
                conn.execute(
                    """
                    INSERT INTO db_pack_entities
                      (pack_id, entity_type, entity_id, payload_json, content_hash, disabled, updated_at)
                    VALUES (?, 'domain', ?, ?, ?, 0, ?)
                    ON CONFLICT(pack_id, entity_type, entity_id) DO NOTHING
                    """,
                    (pid, cloned_dom_id, json.dumps(dom_payload, ensure_ascii=False), dom_hash, now),
                )
            conn.execute(
                """
                INSERT INTO db_pack_entities
                  (pack_id, entity_type, entity_id, payload_json, content_hash, disabled, updated_at)
                VALUES (?, 'skill', ?, ?, ?, 0, ?)
                """,
                (pid, cloned_skill_id, json.dumps(clean_skill, ensure_ascii=False), sk_hash, now),
            )
            record_security_event(
                conn,
                "individual_skill_cloned",
                actor_id=actor_id,
                subject_id=oid,
                meta={
                    "pack_id": pid,
                    "source_skill_id": src_sid,
                    "cloned_skill_id": cloned_skill_id,
                    "revision": new_rev,
                },
            )

    perf_cache.bump_catalog(conn)
    pack_out = get_db_pack(conn, actor, pid)
    return {
        "pack": pack_out,
        "domain": dom_payload,
        "skill": clean_skill,
        "revision": new_rev,
    }


# ---------------------------------------------------------------------------
# Curriculum Assignments (`org`, `user`, `subtree`)
# ---------------------------------------------------------------------------


def list_assignments(
    conn: sqlite3.Connection,
    viewer: Mapping[str, Any],
    pack_id: Optional[str] = None,
    include_revoked: bool = False,
) -> List[Dict[str, Any]]:
    if not authz._is_active_user(viewer):
        raise ForbiddenError("Authentication required.")
    pid_filter = str(pack_id).strip() if pack_id is not None and str(pack_id).strip() else None

    visible_packs = list_db_packs(conn, viewer)
    allowed_pack_ids = {p["pack_id"] for p in visible_packs}
    if pid_filter is not None:
        if pid_filter not in allowed_pack_ids:
            # Verify whether pack exists vs forbidden
            get_db_pack(conn, viewer, pid_filter)
        target_pack_ids = [pid_filter]
    else:
        target_pack_ids = sorted(allowed_pack_ids)

    if not target_pack_ids:
        return []

    placeholders = ",".join("?" for _ in target_pack_ids)
    revoked_clause = "" if include_revoked else "AND a.revoked_at IS NULL"
    with DB_LOCK:
        rows = conn.execute(
            f"""
            SELECT a.*, p.scope AS pack_scope, p.owner_user_id AS pack_owner_user_id,
                   tu.display_name AS target_user_name
            FROM curriculum_assignments a
            JOIN db_packs p ON p.pack_id = a.pack_id
            LEFT JOIN users tu ON tu.id = a.target_user_id
            WHERE a.pack_id IN ({placeholders}) {revoked_clause}
            ORDER BY a.id ASC
            """,
            tuple(target_pack_ids),
        ).fetchall()

    return _filter_visible_assignments(conn, viewer, rows)


def create_assignment(
    conn: sqlite3.Connection,
    actor: Mapping[str, Any],
    pack_id: str,
    target_type: str,
    target_user_id: Any = None,
) -> Dict[str, Any]:
    pid = str(pack_id or "").strip()
    ttype = str(target_type or "").strip()
    if not pid:
        raise ValidationError("pack_id is required.")
    if ttype not in VALID_ASSIGNMENT_TARGETS:
        raise ValidationError(f"target_type must be one of {VALID_ASSIGNMENT_TARGETS}.")

    tuid = _parse_optional_int(target_user_id, "target_user_id")
    if ttype == "org" and tuid is not None:
        raise ValidationError("target_user_id must be null when target_type is 'org'.")
    if ttype in ("user", "subtree") and tuid is None:
        raise ValidationError(f"target_user_id is required when target_type is '{ttype}'.")

    # Enforce authz BEFORE revealing pack existence
    if not authz.can_assign_pack(conn, actor, ttype, tuid):
        raise ForbiddenError("You do not have permission to assign this curriculum pack to that target.")

    now = utc_now_iso()
    actor_id = int(actor["id"])
    is_super = bool(actor.get("is_super_admin"))
    with DB_LOCK:
        prow = conn.execute("SELECT * FROM db_packs WHERE pack_id = ?", (pid,)).fetchone()
        if prow is None:
            if not is_super and pid.startswith("ind-"):
                raise ForbiddenError(_IND_PACK_FORBIDDEN_MSG)
            raise NotFoundError(f"DB pack '{pid}' not found.")

        if str(prow["scope"]) == "individual":
            if ttype != "user" or tuid != prow["owner_user_id"]:
                if not is_super:
                    raise ForbiddenError(_IND_PACK_FORBIDDEN_MSG)
                raise ForbiddenError("Individual packs can only be assigned to their owner.")

        existing = conn.execute(
            """
            SELECT a.*, tu.display_name AS target_user_name
            FROM curriculum_assignments a
            LEFT JOIN users tu ON tu.id = a.target_user_id
            WHERE a.pack_id = ? AND a.target_type = ?
              AND ((a.target_user_id IS NULL AND ? IS NULL) OR a.target_user_id = ?)
              AND a.revoked_at IS NULL
            ORDER BY a.id DESC LIMIT 1
            """,
            (pid, ttype, tuid, tuid),
        ).fetchone()
        if existing is not None:
            return _serialize_assignment_row(existing)

        with conn:
            cur = conn.execute(
                """
                INSERT INTO curriculum_assignments
                  (pack_id, target_type, target_user_id, assigned_by, created_at, revoked_at)
                VALUES (?, ?, ?, ?, ?, NULL)
                """,
                (pid, ttype, tuid, actor_id, now),
            )
            aid = int(cur.lastrowid)
            record_security_event(
                conn,
                "curriculum_assignment_created",
                actor_id=actor_id,
                subject_id=tuid,
                meta={"assignment_id": aid, "pack_id": pid, "target_type": ttype},
            )
            row = conn.execute(
                """
                SELECT a.*, tu.display_name AS target_user_name
                FROM curriculum_assignments a
                LEFT JOIN users tu ON tu.id = a.target_user_id
                WHERE a.id = ?
                """,
                (aid,),
            ).fetchone()

    perf_cache.bump_catalog(conn)
    return _serialize_assignment_row(row)


def create_assignments_batch(
    conn: sqlite3.Connection,
    actor: Mapping[str, Any],
    pack_id: str,
    target_type: str,
    target_user_ids: Any,
) -> List[Dict[str, Any]]:
    """Atomically and idempotently assign `pack_id` to multiple `user` or `subtree` targets."""
    pid = str(pack_id or "").strip()
    ttype = str(target_type or "").strip()
    if not pid:
        raise ValidationError("pack_id is required.")
    if ttype not in ("user", "subtree"):
        raise ValidationError("target_user_ids is only supported when target_type is 'user' or 'subtree'.")
    if not isinstance(target_user_ids, list) or len(target_user_ids) == 0:
        raise ValidationError("target_user_ids must be a non-empty list of user IDs.")
    if len(target_user_ids) > 500:
        raise ValidationError("target_user_ids cannot exceed 500 targets per request.")

    deduped_ids: List[int] = []
    seen: Set[int] = set()
    for raw_uid in target_user_ids:
        uid = _parse_optional_int(raw_uid, "target_user_ids")
        if uid is None or uid <= 0:
            raise ValidationError("Each entry in target_user_ids must be a positive integer.")
        if uid not in seen:
            seen.add(uid)
            deduped_ids.append(uid)

    # Enforce authz for ALL targets BEFORE revealing pack existence
    for uid in deduped_ids:
        if not authz.can_assign_pack(conn, actor, ttype, uid):
            raise ForbiddenError("You do not have permission to assign this curriculum pack to one or more selected targets.")

    now = utc_now_iso()
    actor_id = int(actor["id"])
    is_super = bool(actor.get("is_super_admin"))
    results: List[Dict[str, Any]] = []
    created_any = False

    with DB_LOCK:
        prow = conn.execute("SELECT * FROM db_packs WHERE pack_id = ?", (pid,)).fetchone()
        if prow is None:
            if not is_super and pid.startswith("ind-"):
                raise ForbiddenError(_IND_PACK_FORBIDDEN_MSG)
            raise NotFoundError(f"DB pack '{pid}' not found.")

        if str(prow["scope"]) == "individual":
            if ttype != "user" or any(uid != prow["owner_user_id"] for uid in deduped_ids):
                if not is_super:
                    raise ForbiddenError(_IND_PACK_FORBIDDEN_MSG)
                raise ForbiddenError("Individual packs can only be assigned to their owner.")

        with conn:
            for uid in deduped_ids:
                existing = conn.execute(
                    """
                    SELECT a.*, tu.display_name AS target_user_name
                    FROM curriculum_assignments a
                    LEFT JOIN users tu ON tu.id = a.target_user_id
                    WHERE a.pack_id = ? AND a.target_type = ?
                      AND a.target_user_id = ? AND a.revoked_at IS NULL
                    ORDER BY a.id DESC LIMIT 1
                    """,
                    (pid, ttype, uid),
                ).fetchone()
                if existing is not None:
                    results.append(_serialize_assignment_row(existing))
                    continue

                cur = conn.execute(
                    """
                    INSERT INTO curriculum_assignments
                      (pack_id, target_type, target_user_id, assigned_by, created_at, revoked_at)
                    VALUES (?, ?, ?, ?, ?, NULL)
                    """,
                    (pid, ttype, uid, actor_id, now),
                )
                aid = int(cur.lastrowid)
                created_any = True
                record_security_event(
                    conn,
                    "curriculum_assignment_created",
                    actor_id=actor_id,
                    subject_id=uid,
                    meta={"assignment_id": aid, "pack_id": pid, "target_type": ttype},
                )
                row = conn.execute(
                    """
                    SELECT a.*, tu.display_name AS target_user_name
                    FROM curriculum_assignments a
                    LEFT JOIN users tu ON tu.id = a.target_user_id
                    WHERE a.id = ?
                    """,
                    (aid,),
                ).fetchone()
                results.append(_serialize_assignment_row(row))

    if created_any:
        perf_cache.bump_catalog(conn)
    return results


def revoke_assignment(
    conn: sqlite3.Connection,
    actor: Mapping[str, Any],
    assignment_id: int,
) -> Dict[str, Any]:
    aid = _parse_optional_int(assignment_id, "assignment_id")
    if aid is None:
        raise ValidationError("assignment_id is required.")

    now = utc_now_iso()
    actor_id = int(actor["id"])
    is_super = bool(actor.get("is_super_admin"))
    with DB_LOCK:
        row = conn.execute(
            "SELECT * FROM curriculum_assignments WHERE id = ?", (aid,)
        ).fetchone()
        if row is None:
            if not is_super:
                raise ForbiddenError(_ASSIGNMENT_FORBIDDEN_MSG)
            raise NotFoundError("Assignment not found.")

        if not authz.can_assign_pack(conn, actor, str(row["target_type"]), row["target_user_id"]):
            raise ForbiddenError(_ASSIGNMENT_FORBIDDEN_MSG)

        with conn:
            conn.execute(
                "UPDATE curriculum_assignments SET revoked_at = ? WHERE id = ? AND revoked_at IS NULL",
                (now, aid),
            )
            record_security_event(
                conn,
                "curriculum_assignment_revoked",
                actor_id=actor_id,
                subject_id=row["target_user_id"],
                meta={"assignment_id": aid, "pack_id": row["pack_id"]},
            )
            updated = conn.execute(
                """
                SELECT a.*, tu.display_name AS target_user_name
                FROM curriculum_assignments a
                LEFT JOIN users tu ON tu.id = a.target_user_id
                WHERE a.id = ?
                """,
                (aid,),
            ).fetchone()

    perf_cache.bump_catalog(conn)
    return _serialize_assignment_row(updated)


# ---------------------------------------------------------------------------
# Validate + Preview + Atomic Commit Import (`POST /api/curricula/import`)
# ---------------------------------------------------------------------------


def validate_and_import_bundle(
    conn: sqlite3.Connection,
    actor: Mapping[str, Any],
    body: Mapping[str, Any],
    packs_dir: Optional[Union[str, Path]] = None,
) -> Dict[str, Any]:
    """Validate, preview, and optionally atomically commit a DB pack JSON bundle."""
    if not isinstance(body, Mapping):
        raise ValidationError("Request body must be a JSON object.")

    bundle = body.get("bundle")
    if not isinstance(bundle, Mapping):
        raise ValidationError("'bundle' object is required.")

    raw_pack = bundle.get("pack")
    raw_scope = body.get("scope")
    if raw_scope is None and isinstance(raw_pack, Mapping):
        raw_scope = raw_pack.get("scope")
    scope = str(raw_scope or "shared_db").strip()
    if scope not in VALID_SCOPES:
        raise ValidationError(f"scope must be one of {VALID_SCOPES}.")

    owner_user_id = _parse_optional_int(body.get("owner_user_id"), "owner_user_id")
    commit = bool(body.get("commit", False))
    expected_revision = _parse_expected_revision(body.get("expected_revision"), required=False)
    assign_to = str(body.get("assign_to") or ("owner" if scope == "individual" else "none")).strip().lower()
    if assign_to not in ("org", "owner", "none"):
        raise ValidationError("assign_to must be 'org', 'owner', or 'none'.")

    # Enforce authz BEFORE inspecting DB state or revealing whether a pack exists.
    if scope == "individual":
        if owner_user_id is None:
            raise ValidationError("owner_user_id is required when scope is 'individual'.")
        _require_pack_write_authz(conn, actor, scope, owner_user_id)
    else:
        if owner_user_id is not None:
            raise ValidationError("owner_user_id cannot be set when scope is 'shared_db'.")
        _require_pack_write_authz(conn, actor, scope, None)

    errors: List[str] = []
    warnings: List[str] = []

    if not isinstance(raw_pack, Mapping):
        errors.append("bundle.pack must be an object.")
        raw_pack = {}

    raw_domains = bundle.get("domains")
    raw_skills = bundle.get("skills")
    raw_quizzes = bundle.get("quizzes", [])
    raw_icons = bundle.get("icons", {})

    if not isinstance(raw_domains, list):
        errors.append("bundle.domains must be a list.")
        raw_domains = []
    if not isinstance(raw_skills, list):
        errors.append("bundle.skills must be a list.")
        raw_skills = []
    if raw_quizzes is None:
        raw_quizzes = []
    elif not isinstance(raw_quizzes, list):
        errors.append("bundle.quizzes must be a list when present.")
        raw_quizzes = []
    if raw_icons is None:
        raw_icons = {}
    elif not isinstance(raw_icons, Mapping):
        errors.append("bundle.icons must be an object mapping icon name to SVG text.")
        raw_icons = {}

    if len(raw_domains) > MAX_IMPORT_DOMAINS:
        errors.append(f"bundle.domains exceeds maximum of {MAX_IMPORT_DOMAINS} domains.")
    if len(raw_skills) > MAX_IMPORT_SKILLS:
        errors.append(f"bundle.skills exceeds maximum of {MAX_IMPORT_SKILLS} skills.")
    if len(raw_quizzes) > MAX_IMPORT_QUIZZES:
        errors.append(f"bundle.quizzes exceeds maximum of {MAX_IMPORT_QUIZZES} quizzes.")
    if len(raw_icons) > MAX_IMPORT_ICONS:
        errors.append(f"bundle.icons exceeds maximum of {MAX_IMPORT_ICONS} icons.")

    pack_id = str(raw_pack.get("id") or raw_pack.get("pack_id") or "").strip().lower()
    pack_name = str(raw_pack.get("name") or "").strip()
    pack_version = str(raw_pack.get("version") or "1.0.0").strip()
    pack_desc = str(raw_pack.get("description") or "").strip()
    tree_id = str(raw_pack.get("tree_id") or pack_id).strip()
    tree_name = str(raw_pack.get("tree_name") or pack_name or pack_id).strip()
    tree_desc = str(raw_pack.get("tree_description") or pack_desc).strip()
    ring_horizon_label = str(raw_pack.get("ring_horizon_label") or "").strip()

    try:
        ring_titles = _normalize_ring_titles(raw_pack.get("ring_titles"))
    except ValidationError as exc:
        errors.append(str(exc))
        ring_titles = {}

    pack_id_valid = False
    if not pack_id:
        errors.append("bundle.pack.id is required.")
    elif not _PACK_ID_RE.match(pack_id):
        errors.append("bundle.pack.id must match ^[a-z0-9][a-z0-9_-]{0,63}$.")
    elif scope == "individual" and not pack_id.startswith(f"ind-u{owner_user_id}-"):
        errors.append(
            f"Individual pack bundle.pack.id must start with 'ind-u{owner_user_id}-'."
        )
    elif scope == "shared_db" and (pack_id.startswith("ind-") or pack_id == "local-custom"):
        errors.append(f"shared_db pack id '{pack_id}' uses a reserved prefix or name.")
    else:
        pack_id_valid = True

    if not pack_name:
        errors.append("bundle.pack.name is required.")
    if not pack_version:
        errors.append("bundle.pack.version is required.")

    # Check existing DB pack ownership/scope ONLY after pack_id passes scope/owner prefix
    # checks so invalid/reserved/cross-owner probes NEVER query db_packs or leak existence.
    existing_row = None
    if pack_id_valid:
        with DB_LOCK:
            existing_row = conn.execute(
                "SELECT * FROM db_packs WHERE pack_id = ?", (pack_id,)
            ).fetchone()
    if existing_row is not None:
        existing_scope = str(existing_row["scope"])
        existing_owner = existing_row["owner_user_id"]
        if existing_scope != scope or existing_owner != owner_user_id:
            raise ForbiddenError("Not authorized to modify this pack.")
        _require_pack_write_authz(conn, actor, existing_scope, existing_owner)

    clean_domains: List[Dict[str, Any]] = []
    seen_dom_ids: Set[str] = set()
    for idx, d in enumerate(raw_domains):
        if not isinstance(d, dict):
            errors.append(f"bundle.domains[{idx}]: must be an object.")
            continue
        did = str(d.get("id") or "").strip()
        if not did:
            errors.append(f"bundle.domains[{idx}]: missing 'id'.")
            continue
        if did in seen_dom_ids:
            errors.append(f"bundle.domains[{idx}]: duplicate domain id '{did}'.")
            continue
        seen_dom_ids.add(did)
        dom_clean, d_errs = _validate_and_clean_domain_payload(did, d, scope)
        errors.extend(d_errs)
        clean_domains.append(dom_clean)

    clean_skills: List[Dict[str, Any]] = []
    seen_skill_ids: Set[str] = set()
    for idx, s in enumerate(raw_skills):
        if not isinstance(s, dict):
            errors.append(f"bundle.skills[{idx}]: must be an object.")
            continue
        sid = str(s.get("id") or "").strip()
        if not sid:
            errors.append(f"bundle.skills[{idx}]: missing 'id'.")
            continue
        if sid in seen_skill_ids:
            errors.append(f"bundle.skills[{idx}]: duplicate skill id '{sid}'.")
            continue
        seen_skill_ids.add(sid)
        sk_clean, s_errs = _validate_and_clean_skill_payload(sid, s, scope, warnings=warnings)
        errors.extend(s_errs)
        clean_skills.append(sk_clean)

    clean_quizzes: List[Dict[str, Any]] = []
    seen_quiz_dids: Set[str] = set()
    for idx, q in enumerate(raw_quizzes):
        if not isinstance(q, dict):
            errors.append(f"bundle.quizzes[{idx}]: must be an object.")
            continue
        qdid = str(q.get("domain_id") or "").strip()
        if not qdid:
            errors.append(f"bundle.quizzes[{idx}]: missing 'domain_id'.")
            continue
        if qdid in seen_quiz_dids:
            errors.append(f"bundle.quizzes[{idx}]: duplicate quiz for domain '{qdid}'.")
            continue
        if scope == "individual" and not qdid.startswith("ind-"):
            errors.append(f"bundle.quizzes[{idx}]: individual pack quiz domain_id must start with 'ind-'.")
        seen_quiz_dids.add(qdid)
        clean_quizzes.append(copy.deepcopy(q))

    clean_icons: Dict[str, Dict[str, Any]] = {}
    for raw_name, raw_svg in raw_icons.items():
        ikey = icons.normalize_icon_name(str(raw_name))
        sanitized, i_errs = _validate_and_clean_icon_payload(ikey, raw_svg)
        if i_errs:
            errors.extend(i_errs)
        else:
            clean_icons[ikey] = sanitized

    # Build merged preview catalog for full DAG / cross-pack reference / quiz v2 validation
    fs_cat = packs.load_catalog(conn, packs_dir=packs_dir, include_disabled=True)
    fs_pack_ids = set((fs_cat.get("packs") or {}).keys())
    base_cat = (
        catalog_for(conn, int(owner_user_id), packs_dir=packs_dir, include_disabled=True)
        if owner_user_id is not None
        else fs_cat
    )
    preview_packs = copy.deepcopy(base_cat.get("packs") or {})
    preview_domains = copy.deepcopy(base_cat.get("domains") or {})
    preview_skills = copy.deepcopy(base_cat.get("skills") or {})
    preview_quizzes = copy.deepcopy(base_cat.get("quizzes") or {})

    # Include all other shared_db packs & entities so cross-shared_db collisions are caught.
    if scope == "shared_db":
        other_packs, other_doms, other_sks, other_quizzes = _load_other_shared_db_entities(
            conn, exclude_pack_id=pack_id if existing_row is not None else None
        )
        for opid, opmeta in other_packs.items():
            preview_packs.setdefault(opid, opmeta)
        for odid, odom in other_doms.items():
            preview_domains.setdefault(odid, odom)
        for osid, osk in other_sks.items():
            preview_skills.setdefault(osid, osk)
        for oqid, oq in other_quizzes.items():
            preview_quizzes.setdefault(oqid, oq)

    # ONLY remove old entities of this pack_id when updating an existing DB pack (NEVER pop a filesystem pack!).
    if pack_id and existing_row is not None:
        preview_packs.pop(pack_id, None)
        preview_domains = {k: v for k, v in preview_domains.items() if v.get("pack_id") != pack_id}
        preview_skills = {k: v for k, v in preview_skills.items() if v.get("pack_id") != pack_id}
        preview_quizzes = {k: v for k, v in preview_quizzes.items() if v.get("pack_id") != pack_id}

    # Detect collisions against existing filesystem or DB packs
    if pack_id and (pack_id in preview_packs or pack_id in fs_pack_ids):
        errors.append(f"pack '{pack_id}': collides with an existing pack.")
    for d in clean_domains:
        if d["id"] in preview_domains:
            errors.append(
                f"domain '{d['id']}': collides with an existing domain in pack '{preview_domains[d['id']].get('pack_id')}'."
            )
    for s in clean_skills:
        if s["id"] in preview_skills:
            errors.append(
                f"skill '{s['id']}': collides with an existing skill in pack '{preview_skills[s['id']].get('pack_id')}'."
            )
    for q in clean_quizzes:
        qdid = str(q["domain_id"])
        if qdid in preview_quizzes:
            errors.append(
                f"quiz '{qdid}': collides with an existing quiz in pack '{preview_quizzes[qdid].get('pack_id')}'."
            )
        if qdid not in seen_dom_ids:
            errors.append(
                f"quiz '{qdid}': domain '{qdid}' must be defined in the same bundle."
            )

    if pack_id:
        preview_packs[pack_id] = {
            "id": pack_id,
            "name": pack_name or pack_id,
            "version": pack_version or "1.0.0",
            "pack_scope": scope,
            "is_individual": scope == "individual",
            "owner_user_id": owner_user_id,
        }
    for d in clean_domains:
        d_entry = copy.deepcopy(d)
        d_entry["pack_id"] = pack_id
        preview_domains[d["id"]] = d_entry
    for s in clean_skills:
        s_entry = copy.deepcopy(s)
        s_entry["pack_id"] = pack_id
        preview_skills[s["id"]] = s_entry
    for q in clean_quizzes:
        q_entry = copy.deepcopy(q)
        q_entry["pack_id"] = pack_id
        preview_quizzes[str(q["domain_id"])] = q_entry

    preview_catalog = {
        "packs": preview_packs,
        "domains": preview_domains,
        "skills": preview_skills,
        "quizzes": preview_quizzes,
        "disabled_skill_ids": base_cat.get("disabled_skill_ids") or [],
    }
    cat_errors = graph.validate_catalog(preview_catalog, strict_v2=True, allow_partial_quiz=True)
    # Keep errors touching imported entities or dependency cycles
    imported_markers = (
        {f"pack '{pack_id}'"}
        | {f"domain '{d['id']}'" for d in clean_domains}
        | {f"skill '{s['id']}'" for s in clean_skills}
        | {f"quiz '{q['domain_id']}'" for q in clean_quizzes}
    )
    for cerr in cat_errors:
        if cerr.startswith("dependency cycle") or any(cerr.startswith(m) for m in imported_markers):
            if cerr not in errors:
                errors.append(cerr)

    if existing_row is not None:
        action = "update"
        current_revision = int(existing_row["revision"])
    else:
        action = "create"
        current_revision = 0

    entities_summary: List[Dict[str, Any]] = []
    for d in clean_domains:
        entities_summary.append({"entity_type": "domain", "entity_id": d["id"], "name": d.get("name", d["id"])})
    for s in clean_skills:
        entities_summary.append(
            {
                "entity_type": "skill",
                "entity_id": s["id"],
                "name": s.get("name", s["id"]),
                "skill_type": s.get("skill_type", "capability"),
                "peer_mentorable": bool(s.get("peer_mentorable", True)),
            }
        )
    for q in clean_quizzes:
        entities_summary.append({"entity_type": "quiz", "entity_id": q["domain_id"]})
    for ikey in sorted(clean_icons):
        entities_summary.append({"entity_type": "icon", "entity_id": ikey})

    preview = {
        "pack_id": pack_id,
        "scope": scope,
        "owner_user_id": owner_user_id,
        "action": action,
        "current_revision": current_revision,
        "next_revision": current_revision + 1,
        "domain_count": len(clean_domains),
        "skill_count": len(clean_skills),
        "quiz_count": len(clean_quizzes),
        "icon_count": len(clean_icons),
        "work_activity_count": sum(
            1 for s in clean_skills if (s.get("skill_type") or "capability") == "work_activity"
        ),
        "entities": entities_summary,
    }

    if not commit:
        return {
            "valid": len(errors) == 0,
            "committed": False,
            "errors": errors,
            "warnings": warnings,
            "preview": preview,
        }

    if errors:
        raise ImportValidationError(
            f"Bundle validation failed with {len(errors)} error(s): {errors[0]}",
            errors=errors,
            warnings=warnings,
            preview=preview,
        )

    metadata_extra: Dict[str, Any] = {}
    for mk in ("author", "requires", "recommends"):
        if mk in raw_pack:
            metadata_extra[mk] = raw_pack[mk]

    now = utc_now_iso()
    actor_id = int(actor["id"])

    with DB_LOCK:
        with conn:
            fresh_existing = conn.execute(
                "SELECT * FROM db_packs WHERE pack_id = ?", (pack_id,)
            ).fetchone()
            if fresh_existing is not None:
                if str(fresh_existing["scope"]) != scope or fresh_existing["owner_user_id"] != owner_user_id:
                    raise ForbiddenError("Not authorized to modify this pack.")
                cur_rev = int(fresh_existing["revision"])
                if expected_revision is None or cur_rev != expected_revision:
                    raise RevisionConflictError(
                        f"Pack '{pack_id}' update requires matching expected_revision (current revision {cur_rev}).",
                        current_revision=cur_rev,
                    )
                cur = conn.execute(
                    """
                    UPDATE db_packs
                    SET name = ?, version = ?, description = ?, tree_id = ?, tree_name = ?,
                        tree_description = ?, ring_titles_json = ?, ring_horizon_label = ?,
                        metadata_json = ?, revision = revision + 1, updated_by = ?, updated_at = ?
                    WHERE pack_id = ? AND revision = ?
                    """,
                    (
                        pack_name,
                        pack_version,
                        pack_desc,
                        tree_id,
                        tree_name,
                        tree_desc,
                        json.dumps(ring_titles, sort_keys=True, separators=(",", ":")),
                        ring_horizon_label,
                        json.dumps(metadata_extra, sort_keys=True, separators=(",", ":")),
                        actor_id,
                        now,
                        pack_id,
                        cur_rev,
                    ),
                )
                if cur.rowcount == 0:
                    raise RevisionConflictError(
                        f"Pack '{pack_id}' was concurrently modified.", current_revision=cur_rev
                    )
                final_revision = cur_rev + 1
                conn.execute("DELETE FROM db_pack_entities WHERE pack_id = ?", (pack_id,))
            else:
                if expected_revision is not None and expected_revision != 0:
                    raise RevisionConflictError(
                        f"Pack '{pack_id}' does not exist yet (current revision 0).",
                        current_revision=0,
                    )
                conn.execute(
                    """
                    INSERT INTO db_packs (
                      pack_id, scope, owner_user_id, name, version, description,
                      tree_id, tree_name, tree_description, ring_titles_json,
                      ring_horizon_label, metadata_json, revision, disabled,
                      created_by, updated_by, created_at, updated_at
                    )
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 1, 0, ?, ?, ?, ?)
                    """,
                    (
                        pack_id,
                        scope,
                        owner_user_id,
                        pack_name,
                        pack_version,
                        pack_desc,
                        tree_id,
                        tree_name,
                        tree_desc,
                        json.dumps(ring_titles, sort_keys=True, separators=(",", ":")),
                        ring_horizon_label,
                        json.dumps(metadata_extra, sort_keys=True, separators=(",", ":")),
                        actor_id,
                        actor_id,
                        now,
                        now,
                    ),
                )
                final_revision = 1
                if scope == "individual" and owner_user_id is not None:
                    conn.execute(
                        """
                        INSERT INTO curriculum_assignments
                          (pack_id, target_type, target_user_id, assigned_by, created_at, revoked_at)
                        VALUES (?, 'user', ?, ?, ?, NULL)
                        """,
                        (pack_id, owner_user_id, actor_id, now),
                    )
                elif scope == "shared_db" and assign_to == "org":
                    conn.execute(
                        """
                        INSERT INTO curriculum_assignments
                          (pack_id, target_type, target_user_id, assigned_by, created_at, revoked_at)
                        VALUES (?, 'org', NULL, ?, ?, NULL)
                        """,
                        (pack_id, actor_id, now),
                    )

            for d in clean_domains:
                conn.execute(
                    """
                    INSERT INTO db_pack_entities
                      (pack_id, entity_type, entity_id, payload_json, content_hash, disabled, updated_at)
                    VALUES (?, 'domain', ?, ?, ?, 0, ?)
                    """,
                    (
                        pack_id,
                        d["id"],
                        json.dumps(d, ensure_ascii=False),
                        packs.compute_content_hash(d),
                        now,
                    ),
                )
            for s in clean_skills:
                conn.execute(
                    """
                    INSERT INTO db_pack_entities
                      (pack_id, entity_type, entity_id, payload_json, content_hash, disabled, updated_at)
                    VALUES (?, 'skill', ?, ?, ?, 0, ?)
                    """,
                    (
                        pack_id,
                        s["id"],
                        json.dumps(s, ensure_ascii=False),
                        packs.compute_skill_hash(s),
                        now,
                    ),
                )
            for q in clean_quizzes:
                conn.execute(
                    """
                    INSERT INTO db_pack_entities
                      (pack_id, entity_type, entity_id, payload_json, content_hash, disabled, updated_at)
                    VALUES (?, 'quiz', ?, ?, ?, 0, ?)
                    """,
                    (
                        pack_id,
                        q["domain_id"],
                        json.dumps(q, ensure_ascii=False),
                        packs.compute_content_hash(q),
                        now,
                    ),
                )
            for ikey, idata in clean_icons.items():
                conn.execute(
                    """
                    INSERT INTO db_pack_entities
                      (pack_id, entity_type, entity_id, payload_json, content_hash, disabled, updated_at)
                    VALUES (?, 'icon', ?, ?, ?, 0, ?)
                    """,
                    (
                        pack_id,
                        ikey,
                        json.dumps(idata, ensure_ascii=False),
                        packs.compute_content_hash(idata),
                        now,
                    ),
                )
            record_security_event(
                conn,
                "curriculum_pack_imported",
                actor_id=actor_id,
                subject_id=owner_user_id,
                meta={
                    "pack_id": pack_id,
                    "scope": scope,
                    "action": action,
                    "revision": final_revision,
                    "domain_count": len(clean_domains),
                    "skill_count": len(clean_skills),
                },
            )

    perf_cache.bump_catalog(conn)
    saved_pack = get_db_pack(conn, actor, pack_id)
    preview["next_revision"] = final_revision
    return {
        "valid": True,
        "committed": True,
        "errors": [],
        "warnings": warnings,
        "pack": saved_pack,
        "revision": final_revision,
        "preview": preview,
    }
