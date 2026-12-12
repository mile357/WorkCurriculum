"""Evaluated learner state aggregation (`GET /api/state`) and operational admin roster stats."""

from __future__ import annotations

import json
import sqlite3
from typing import Any, Dict, List, Mapping, Optional, Set

from lc_engine import authz
from lc_engine.db import DB_LOCK
from lc_engine.graph import get_quiz_covered_skill_ids, get_quiz_schema_version
from lc_engine.ledger.badges import compute_earned_badges
from lc_engine.ledger.celebrations import evaluate_celebrations_for_state
from lc_engine.ledger.standings import (
    _evaluate_graph,
    get_active_skill_ids,
    get_learner_standings,
    get_user_tree_preferences,
    resolve_user_visible_tree_ids,
)
from lc_engine.org import get_user_by_id, list_users_raw
from lc_engine.packs import compute_skill_hash


def build_learner_state(
    conn: sqlite3.Connection,
    learner_id: int,
    catalog: Dict[str, Any],
    viewer: Optional[Mapping[str, Any]] = None,
    include_approvers: bool = True,
    viewer_is_self: Optional[bool] = None,
) -> Dict[str, Any]:
    learner = get_user_by_id(conn, learner_id)
    effective_viewer: Mapping[str, Any] = viewer if viewer is not None else learner
    is_self = (
        bool(viewer_is_self)
        if viewer_is_self is not None
        else (int(effective_viewer["id"]) == int(learner["id"]))
    )

    standings = get_learner_standings(conn, learner_id)
    achieved_levels = {
        sid: data["achieved_level"]
        for sid, data in standings.items()
        if data["achieved_level"] > 0.0
    }
    eval_res = _evaluate_graph(catalog, achieved_levels)
    active_ids = get_active_skill_ids(conn, learner_id)
    active_set = set(active_ids)

    with DB_LOCK:
        pending_rows = conn.execute(
            """
            SELECT id, domain_id, proposals_json, created_at
            FROM placement_submissions
            WHERE learner_id = ? AND status = 'pending'
            ORDER BY id DESC
            """,
            (learner_id,),
        ).fetchall()
    pending_quiz_by_domain: Dict[str, int] = {}
    pending_proposed_by_skill: Dict[str, float] = {}
    pending_created_by_skill: Dict[str, str] = {}
    for r in pending_rows:
        did = r["domain_id"]
        if did in pending_quiz_by_domain:
            continue
        pending_quiz_by_domain[did] = r["id"]
        sub_created = str(r["created_at"] or "")
        try:
            raw_proposals = json.loads(r["proposals_json"])
        except Exception:
            raw_proposals = []
        if isinstance(raw_proposals, list):
            for item in raw_proposals:
                if not isinstance(item, dict):
                    continue
                sid_prop = str(item.get("skill_id") or "").strip()
                if not sid_prop:
                    continue
                try:
                    lvl_prop = min(max(float(item.get("proposed_level", 0.0)), 0.0), 2.0)
                except (TypeError, ValueError):
                    lvl_prop = 0.0
                if lvl_prop > 0.0:
                    pending_proposed_by_skill[sid_prop] = max(
                        pending_proposed_by_skill.get(sid_prop, 0.0), lvl_prop
                    )
                    if sub_created and sub_created > pending_created_by_skill.get(sid_prop, ""):
                        pending_created_by_skill[sid_prop] = sub_created

    badge_data = compute_earned_badges(catalog, standings, eval_res)
    domain_badges_by_id = badge_data["domain_badges_by_id"]
    skill_badges_by_id = badge_data["skill_badges_by_id"]

    quizzes = catalog.get("quizzes", {})
    cached_quiz_covered = getattr(catalog, "_quiz_covered", None)
    quiz_covered_by_domain: Mapping[str, Any] = (
        cached_quiz_covered
        if isinstance(cached_quiz_covered, Mapping)
        else {did: get_quiz_covered_skill_ids(q) for did, q in quizzes.items()}
    )
    eval_domains = eval_res.get("domains", {})
    domains_out: List[Dict[str, Any]] = []
    for did, d_def in catalog.get("domains", {}).items():
        d_eval = eval_domains.get(did, {})
        quiz_obj = quizzes.get(did)
        dom_badge = domain_badges_by_id.get(did)
        domains_out.append(
            {
                "id": did,
                "name": d_def.get("name", did),
                "short_name": d_def.get("short_name", d_def.get("name", did)),
                "ring": d_def.get("ring", 1),
                "order": d_def.get("order", 999),
                "icon": d_def.get("icon", "circle"),
                "badge_icon": d_def.get("badge_icon") or None,
                "badge_earned": dom_badge is not None,
                "badge_earned_at": dom_badge["earned_at"] if dom_badge else None,
                "accent_hint": d_def.get("accent_hint", "#00ABA9"),
                "description": d_def.get("description", ""),
                "pack_id": d_def.get("pack_id", ""),
                "pack_scope": d_def.get("pack_scope", "filesystem"),
                "is_individual": bool(d_def.get("is_individual", False)),
                "owner_user_id": d_def.get("owner_user_id"),
                "unlocked": bool(d_eval.get("unlocked", False)),
                "unlock_rules": d_def.get("unlock_rules"),
                "unmet_requirements": list(d_eval.get("unmet_requirements", [])),
                "stats": d_eval.get(
                    "stats", {"total": 0, "unlocked": 0, "proficient": 0, "mastered": 0}
                ),
                "has_quiz": did in quizzes,
                "quiz_schema_version": get_quiz_schema_version(quiz_obj),
                "pending_quiz_submission_id": pending_quiz_by_domain.get(did),
            }
        )
    domains_out.sort(key=lambda d: (d["ring"], d["order"], d["name"].lower()))

    approval_ctx = (
        authz.build_skill_approval_context(conn, effective_viewer, learner_id, catalog)
        if include_approvers
        else None
    )

    eval_skills = eval_res.get("skills", {})
    cached_skill_hashes = getattr(catalog, "_skill_hashes", None)
    skills_out: List[Dict[str, Any]] = []
    for sid, s_def in catalog.get("skills", {}).items():
        s_eval = eval_skills.get(sid, {})
        standing = standings.get(sid)
        achieved = standing["achieved_level"] if standing else 0.0
        status = s_eval.get("status", "locked")
        if status == "mastered":
            status = "unlocked"
        effective = float(s_eval.get("effective_level", 0.0))
        dom_id = s_def.get("domain_id", "")
        raw_resources = s_def.get("resources")
        proposed_lvl = pending_proposed_by_skill.get(sid, 0.0)
        pending_proposed = proposed_lvl if proposed_lvl > effective else None
        endorsements_list = standing["endorsements"] if standing else []
        last_endorsement_at = str(endorsements_list[0].get("created_at") or "") if endorsements_list else ""
        last_pending_at = pending_created_by_skill.get(sid, "") if pending_proposed else ""
        last_activity_at = max(last_endorsement_at, last_pending_at) or None
        s_badge = skill_badges_by_id.get(sid)
        badge_tier = (
            "gold"
            if effective >= 4.0
            else ("solid" if effective >= 3.0 else ("preview" if effective >= 2.0 else None))
        )
        approval_info = (
            authz.get_skill_approval_info(
                conn, effective_viewer, learner_id, sid, catalog, context=approval_ctx
            )
            if approval_ctx is not None
            else {
                "viewer_can_approve": False,
                "viewer_max_level": None,
                "chips": [],
                "pending_request": None,
            }
        )
        raw_wc = s_def.get("work_context")
        work_context = (
            [str(item).strip() for item in raw_wc if isinstance(item, str) and item.strip()]
            if isinstance(raw_wc, list)
            else []
        )
        is_individual = bool(s_def.get("is_individual", False)) or str(sid).startswith("ind-")
        peer_mentorable = authz.is_skill_peer_mentorable(sid, s_def)
        current_skill_hash = (
            cached_skill_hashes[sid]
            if isinstance(cached_skill_hashes, Mapping) and sid in cached_skill_hashes
            else compute_skill_hash(s_def)
        )
        latest_end_hash = endorsements_list[0].get("skill_hash") if endorsements_list else None
        rubric_changed = bool(latest_end_hash and latest_end_hash != current_skill_hash)
        skills_out.append(
            {
                "id": sid,
                "domain_id": dom_id,
                "pack_id": s_def.get("pack_id", ""),
                "pack_scope": s_def.get("pack_scope", "filesystem"),
                "is_individual": is_individual,
                "owner_user_id": s_def.get("owner_user_id"),
                "cloned_from_skill_id": s_def.get("cloned_from_skill_id"),
                "name": s_def.get("name", sid),
                "summary": s_def.get("summary", ""),
                "order": s_def.get("order", 999),
                "skill_type": s_def.get("skill_type") or "capability",
                "work_context": work_context,
                "work_context_active": bool(len(work_context) > 0 and effective >= 2.0),
                "peer_mentorable": peer_mentorable,
                "experience_level": s_def.get("experience_level"),
                "current_skill_hash": current_skill_hash,
                "rubric_changed": rubric_changed,
                "badge_icon": s_def.get("badge_icon") or None,
                "badge_tier": badge_tier,
                "badge_earned_at": s_badge["earned_at"] if s_badge else None,
                "resources": list(raw_resources) if isinstance(raw_resources, list) else [],
                "has_quiz_check": sid in quiz_covered_by_domain.get(dom_id, set()),
                "scale": s_def.get("scale", {}),
                "unlock_rules": s_def.get("unlock_rules"),
                "status": status,
                "achieved_level": achieved,
                "effective_level": effective,
                "pending_proposed_level": pending_proposed,
                "last_activity_at": last_activity_at,
                "unmet_requirements": list(s_eval.get("unmet_requirements", [])),
                "pending_peer_endorsement": standing["pending_peer_endorsement"] if standing else None,
                "approval": approval_info,
                "endorsements": endorsements_list,
                "is_active": sid in active_set,
                "is_overridden": bool(s_def.get("is_overridden", False)),
            }
        )
    skills_out.sort(key=lambda s: (s["domain_id"], s["order"], s["name"].lower()))

    valid_skill_ids = set(catalog.get("skills", {}).keys())
    celebrations_payload, _ = evaluate_celebrations_for_state(
        conn,
        learner_id,
        catalog,
        badge_data,
        domains_out,
        skills_out,
        viewer_is_self=is_self,
    )

    tree_prefs = get_user_tree_preferences(conn, learner_id)
    visible_tree_ids = resolve_user_visible_tree_ids(
        catalog, tree_prefs, achieved_levels, active_ids
    )
    visible_tree_set = set(visible_tree_ids)
    trees_out: List[Dict[str, Any]] = []
    for t in catalog.get("trees", []):
        tid = str(t.get("id") or "")
        dom_ids = list(t.get("domain_ids") or [])
        dom_set = set(dom_ids)
        t_skills = [s for s in skills_out if s["domain_id"] in dom_set]
        earned_skill_count = sum(1 for s in t_skills if s["achieved_level"] > 0.0)
        earned_badge_count = sum(1 for s in t_skills if s["effective_level"] >= 3.0) + sum(
            1 for d in domains_out if d["id"] in dom_set and d.get("badge_earned")
        )
        trees_out.append(
            {
                **t,
                "description": str(t.get("description") or ""),
                "domain_count": len(dom_ids),
                "skill_count": len(t_skills),
                "visible": tid in visible_tree_set,
                "earned_skill_count": earned_skill_count,
                "earned_badge_count": earned_badge_count,
                "pack_scopes": list(t.get("pack_scopes") or ["filesystem"]),
                "has_individual_packs": bool(t.get("has_individual_packs", False)),
            }
        )

    payload: Dict[str, Any] = {
        "viewer": {
            "id": int(effective_viewer["id"]),
            "is_self": is_self,
            "can_view": True,
            "can_request_signoff": is_self,
            "can_author_curricula": bool(effective_viewer.get("can_author_curricula")),
            "is_super_admin": bool(effective_viewer.get("is_super_admin")),
            "has_reports": bool(effective_viewer.get("has_reports")),
        },
        "learner": {
            "id": learner["id"],
            "name": learner["display_name"],
            "display_name": learner["display_name"],
            "email": learner["email"],
            "job_title": learner["job_title"],
            "manager_id": learner["manager_id"],
            "is_super_admin": learner["is_super_admin"],
            "can_author_curricula": learner["can_author_curricula"],
            "mentor_listing_opt_in": learner["mentor_listing_opt_in"],
        },
        "badges": badge_data["badges"],
        "custom_icons": catalog.get("icons", {}),
        "celebrations": celebrations_payload,
        "ring_breadth": eval_res.get("ring_breadth", {}),
        "ring_breadth_by_tree": eval_res.get("ring_breadth_by_tree", {}),
        "trees": trees_out,
        "visible_tree_ids": visible_tree_ids,
        "active_skill_ids": [sid for sid in active_ids if sid in valid_skill_ids],
        "domains": domains_out,
        "skills": skills_out,
    }
    if is_self:
        payload["progress_summary"] = compute_progress_summary(catalog, skills_out, domains_out)
    return payload


def compute_progress_summary(
    catalog: Mapping[str, Any],
    skills_out: List[Mapping[str, Any]],
    domains_out: List[Mapping[str, Any]],
) -> Dict[str, Any]:
    """Plain cumulative per-tree capability counts for the learner's own Home.

    Counts are derived live from `effective_level` (so suspended skills pause cleanly):
    `foundations_count` >= 2.0, `proficient_count` >= 3.0 (includes advanced),
    `advanced_count` >= 4.0, and `domains_complete_count` = enabled domains whose
    enabled skills are all >= 3.0 (Domain Completion Badges). No points or ranks.
    """
    by_tree: Dict[str, Dict[str, int]] = {}
    for tree in catalog.get("trees") or []:
        tid = str(tree.get("id") or "")
        if not tid:
            continue
        dom_set = {str(d) for d in (tree.get("domain_ids") or [])}
        tree_domains = [d for d in domains_out if d["id"] in dom_set]
        tree_skills = [s for s in skills_out if s["domain_id"] in dom_set]
        unlocked = [s for s in tree_skills if s.get("status") == "unlocked"]
        by_tree[tid] = {
            "foundations_count": sum(1 for s in unlocked if float(s["effective_level"]) >= 2.0),
            "proficient_count": sum(1 for s in unlocked if float(s["effective_level"]) >= 3.0),
            "advanced_count": sum(1 for s in unlocked if float(s["effective_level"]) >= 4.0),
            "domains_complete_count": sum(1 for d in tree_domains if d.get("badge_earned")),
            "domains_total": len(tree_domains),
            "skills_total": len(tree_skills),
        }
    return {"by_tree": by_tree}


def list_admin_users_with_stats(
    conn: sqlite3.Connection, catalog: Optional[Dict[str, Any]] = None
) -> List[Dict[str, Any]]:
    """Admin directory with operational stats only (no XP, levels, ranks, or mastery counts)."""
    users = list_users_raw(conn, include_archived=True)
    with DB_LOCK:
        grant_rows = conn.execute(
            """
            SELECT approver_id, COUNT(*) AS cnt
            FROM endorsements
            WHERE revoked_by_batch_id IS NULL AND approver_id IS NOT NULL
            GROUP BY approver_id
            """
        ).fetchall()
        active_rows = conn.execute(
            "SELECT user_id, COUNT(*) AS cnt FROM active_skills GROUP BY user_id"
        ).fetchall()
        pending_rows = conn.execute(
            """
            SELECT learner_id, COUNT(DISTINCT domain_id) AS cnt
            FROM placement_submissions
            WHERE status = 'pending'
            GROUP BY learner_id
            """
        ).fetchall()
        cred_rows = conn.execute(
            "SELECT user_id, username FROM local_credentials"
        ).fetchall()
        sso_rows = conn.execute(
            "SELECT user_id, provider FROM user_identities WHERE provider != 'local' ORDER BY provider ASC"
        ).fetchall()

    grants_by_user = {r["approver_id"]: r["cnt"] for r in grant_rows}
    active_by_user = {r["user_id"]: r["cnt"] for r in active_rows}
    pending_by_user = {r["learner_id"]: r["cnt"] for r in pending_rows}
    username_by_user = {r["user_id"]: r["username"] for r in cred_rows}
    sso_providers_by_user: Dict[int, List[str]] = {}
    for sr in sso_rows:
        sso_providers_by_user.setdefault(int(sr["user_id"]), []).append(str(sr["provider"]))

    return [
        {
            "id": u["id"],
            "display_name": u["display_name"],
            "name": u["display_name"],
            "email": u["email"],
            "job_title": u["job_title"],
            "manager_id": u["manager_id"],
            "is_super_admin": u["is_super_admin"],
            "can_author_curricula": u["can_author_curricula"],
            "mentor_listing_opt_in": u["mentor_listing_opt_in"],
            "has_reports": u["has_reports"],
            "has_local_credentials": u["has_local_credentials"],
            "username": username_by_user.get(u["id"]),
            "totp_enabled": u["totp_enabled"],
            "entra_linked": u["entra_linked"],
            "sso_linked": bool(u.get("sso_linked") or u["entra_linked"] or sso_providers_by_user.get(u["id"])),
            "sso_providers": sso_providers_by_user.get(u["id"], []),
            "archived_at": u.get("archived_at"),
            "created_at": u.get("created_at"),
            "updated_at": u.get("updated_at"),
            "active_skill_count": active_by_user.get(u["id"], 0),
            "endorsements_granted": grants_by_user.get(u["id"], 0),
            "pending_placements_count": pending_by_user.get(u["id"], 0),
        }
        for u in users
    ]
