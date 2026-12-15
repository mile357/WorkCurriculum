"""Lightweight one-level subtree Team view (`GET /api/team`) and scoped people search (`GET /api/people/search`)."""

from __future__ import annotations

import sqlite3
from collections import defaultdict
from typing import Any, Callable, Dict, List, Mapping, Optional, Set

from lc_engine import authz
from lc_engine.db import DB_LOCK
from lc_engine.errors import ForbiddenError, NotFoundError, ValidationError
from lc_engine.ledger.signoff_requests import list_signoff_requests
from lc_engine.ledger.standings import (
    _evaluate_graph,
    _skill_is_unlocked_l4,
    get_active_skill_ids,
    get_learner_achieved_levels,
    get_learners_achieved_levels_batch,
)
from lc_engine.org import get_ancestor_ids, get_descendant_ids, get_direct_reports, get_user_by_id


def build_team_view(
    conn: sqlite3.Connection,
    viewer: Mapping[str, Any],
    root_id: Optional[int],
    catalog: Dict[str, Any],
    catalog_resolver: Optional[Callable[[int], Dict[str, Any]]] = None,
) -> Dict[str, Any]:
    """Return lightweight one-level subtree view (zero mastery counts, zero last_activity)."""
    vid = int(viewer["id"])
    target_root_id = int(root_id) if root_id is not None else vid
    visible = authz.visible_subject_ids(conn, viewer)
    if target_root_id not in visible:
        raise ForbiddenError("You do not have permission to view this team subtree.")

    root_user = get_user_by_id(conn, target_root_id)
    direct_reports = [m for m in get_direct_reports(conn, target_root_id) if int(m["id"]) in visible]
    skills_map = catalog.get("skills", {})

    # Build breadcrumbs from highest visible ancestor down to target_root_id
    ancestors = get_ancestor_ids(conn, target_root_id)
    visible_ancestors = [aid for aid in reversed(ancestors) if aid in visible]
    breadcrumbs: List[Dict[str, Any]] = []
    for aid in visible_ancestors:
        u = get_user_by_id(conn, aid)
        breadcrumbs.append({"id": u["id"], "display_name": u["display_name"]})
    breadcrumbs.append({"id": root_user["id"], "display_name": root_user["display_name"]})

    # Count active direct reports strictly within `visible` for root and each member
    member_ids = [int(m["id"]) for m in direct_reports]
    all_count_ids = [target_root_id] + member_ids
    placeholders = ",".join("?" for _ in all_count_ids)
    with DB_LOCK:
        rep_rows = conn.execute(
            f"""
            SELECT manager_id, id
            FROM users
            WHERE manager_id IN ({placeholders}) AND archived_at IS NULL
            """,
            tuple(all_count_ids),
        ).fetchall()
        placement_rows = (
            conn.execute(
                f"""
                SELECT learner_id, COUNT(DISTINCT domain_id) AS cnt
                FROM placement_submissions
                WHERE learner_id IN ({','.join('?' for _ in member_ids)}) AND status = 'pending'
                GROUP BY learner_id
                """,
                tuple(member_ids),
            ).fetchall()
            if member_ids
            else []
        )
    rep_counts: Dict[int, int] = defaultdict(int)
    for r in rep_rows:
        if int(r["id"]) in visible:
            rep_counts[int(r["manager_id"])] += 1
    pending_placements = {int(r["learner_id"]): int(r["cnt"]) for r in placement_rows}

    # Deduplicate catalog_resolver calls within a single build_team_view request
    req_cat_cache: Dict[int, Dict[str, Any]] = {target_root_id: catalog}

    def _resolve_cat(uid: int) -> Dict[str, Any]:
        if catalog_resolver is None:
            return catalog
        uid_int = int(uid)
        cached_c = req_cat_cache.get(uid_int)
        if cached_c is None:
            cached_c = catalog_resolver(uid_int)
            req_cat_cache[uid_int] = cached_c
        return cached_c

    # Fetch all incoming requests addressed to viewer
    reqs_data = list_signoff_requests(
        conn, vid, catalog, catalog_resolver=_resolve_cat if catalog_resolver is not None else None
    )
    incoming_all = reqs_data["incoming"]
    reqs_by_member: Dict[int, List[Dict[str, Any]]] = defaultdict(list)
    member_id_set = set(member_ids)
    incoming_peer_requests: List[Dict[str, Any]] = []
    for req in incoming_all:
        lid = int(req["learner_id"])
        if lid in member_id_set:
            reqs_by_member[lid].append(
                {
                    "id": req["id"],
                    "skill_id": req["skill_id"],
                    "skill_name": req["skill_name"],
                    "current_level": req["current_level"],
                    "target_level": req["target_level"],
                    "created_at": req["created_at"],
                    "expires_at": req["expires_at"],
                }
            )
        else:
            incoming_peer_requests.append(req)

    active_by_member: Dict[int, List[str]] = defaultdict(list)
    if member_ids:
        m_placeholders = ",".join("?" for _ in member_ids)
        with DB_LOCK:
            act_rows = conn.execute(
                f"""
                SELECT user_id, skill_id
                FROM active_skills
                WHERE user_id IN ({m_placeholders})
                ORDER BY user_id ASC, pinned_at ASC, skill_id ASC
                """,
                tuple(member_ids),
            ).fetchall()
        for ar in act_rows:
            active_by_member[int(ar["user_id"])].append(ar["skill_id"])

    active_member_ids = [mid for mid in member_ids if active_by_member.get(mid)]
    achieved_by_member = get_learners_achieved_levels_batch(conn, active_member_ids)

    members_out: List[Dict[str, Any]] = []
    for m in direct_reports:
        mid = int(m["id"])
        active_ids = active_by_member.get(mid, [])
        focus_items: List[Dict[str, Any]] = []
        if active_ids:
            m_cat = _resolve_cat(mid)
            m_skills_map = m_cat.get("skills", {})
            achieved = achieved_by_member.get(mid, {})
            eval_res = _evaluate_graph(m_cat, achieved, read_only=True)
            eval_skills = eval_res.get("skills", {})
            for sid in active_ids[:5]:
                s_def = m_skills_map.get(sid)
                if s_def is None:
                    continue
                s_eval = eval_skills.get(sid, {})
                focus_items.append(
                    {
                        "skill_id": sid,
                        "name": s_def.get("name", sid),
                        "effective_level": float(s_eval.get("effective_level", 0.0)),
                    }
                )

        rcount = rep_counts.get(mid, 0)
        members_out.append(
            {
                "id": mid,
                "display_name": m["display_name"],
                "job_title": m["job_title"],
                "is_super_admin": m["is_super_admin"],
                "can_author_curricula": m["can_author_curricula"],
                "has_reports": rcount > 0,
                "report_count": rcount,
                "focus": focus_items,
                "pending_requests_for_viewer": reqs_by_member.get(mid, []),
                "pending_placements_count": pending_placements.get(mid, 0),
            }
        )

    root_rcount = rep_counts.get(target_root_id, 0)
    return {
        "root": {
            "id": root_user["id"],
            "display_name": root_user["display_name"],
            "job_title": root_user["job_title"],
            "manager_id": root_user["manager_id"],
            "is_super_admin": root_user["is_super_admin"],
            "can_author_curricula": root_user["can_author_curricula"],
            "has_reports": root_rcount > 0,
            "report_count": root_rcount,
        },
        "breadcrumbs": breadcrumbs,
        "members": members_out,
        "incoming_peer_requests": incoming_peer_requests,
    }


def search_people(
    conn: sqlite3.Connection,
    viewer: Mapping[str, Any],
    query: str = "",
    scope: str = "subtree",
    skill_id: Optional[str] = None,
    catalog: Optional[Dict[str, Any]] = None,
    limit: int = 25,
    managers_only: bool = False,
    assignable_only: bool = False,
) -> List[Dict[str, Any]]:
    clean_scope = str(scope or "subtree").strip().lower()
    if clean_scope not in ("subtree", "mentors"):
        raise ValidationError("scope must be 'subtree' or 'mentors'.")
    q_lower = str(query or "").strip().lower()
    max_limit = 50 if clean_scope == "mentors" else 200
    safe_limit = max(1, min(int(limit or 25), max_limit))
    vid = int(viewer["id"])

    if clean_scope == "mentors":
        sid = str(skill_id or "").strip()
        if not sid:
            raise ValidationError("skill_id is required when scope='mentors'.")
        if catalog is None or sid not in catalog.get("skills", {}):
            raise NotFoundError(f"Skill '{sid}' not found.")
        if not authz.is_skill_peer_mentorable(sid, catalog["skills"].get(sid)):
            return []
        with DB_LOCK:
            candidates = conn.execute(
                """
                SELECT DISTINCT u.id, u.display_name, u.job_title
                FROM endorsements e
                JOIN users u ON u.id = e.learner_id
                WHERE e.skill_id = ?
                  AND e.level_x2 = 8
                  AND e.revoked_by_batch_id IS NULL
                  AND u.archived_at IS NULL
                  AND u.mentor_listing_opt_in = 1
                  AND u.id != ?
                ORDER BY u.display_name COLLATE NOCASE ASC, u.id ASC
                """,
                (sid, vid),
            ).fetchall()
        filtered_candidates = [
            c
            for c in candidates
            if not q_lower
            or q_lower in c["display_name"].lower()
            or q_lower in (c["job_title"] or "").lower()
        ]
        achieved_by_cand = get_learners_achieved_levels_batch(
            conn, [int(c["id"]) for c in filtered_candidates]
        )
        from lc_engine.perf_cache import eval_peer_graph_cached

        results: List[Dict[str, Any]] = []
        for c in filtered_candidates:
            cid = int(c["id"])
            achieved = achieved_by_cand.get(cid, {})
            if float(achieved.get(sid, 0.0)) < 4.0:
                continue
            eval_res = eval_peer_graph_cached(catalog, achieved)
            if _skill_is_unlocked_l4(eval_res, sid):
                results.append(
                    {
                        "id": c["id"],
                        "display_name": c["display_name"],
                        "job_title": c["job_title"] or "",
                        "relation": "mentor",
                    }
                )
                if len(results) >= safe_limit:
                    break
        return results

    # scope == "subtree"
    if assignable_only:
        if viewer.get("is_super_admin"):
            visible = authz.visible_subject_ids(conn, viewer)
        else:
            visible = get_descendant_ids(conn, vid)
    else:
        visible = authz.visible_subject_ids(conn, viewer)
    if not visible:
        return []
    placeholders = ",".join("?" for _ in visible)
    with DB_LOCK:
        rows = conn.execute(
            f"""
            SELECT u.id, u.display_name, u.email, u.job_title, u.manager_id,
                   m.display_name AS manager_name,
                   (SELECT COUNT(*) FROM users r WHERE r.manager_id = u.id AND r.archived_at IS NULL) AS report_count
            FROM users u
            LEFT JOIN users m ON m.id = u.manager_id AND m.archived_at IS NULL
            WHERE u.id IN ({placeholders}) AND u.archived_at IS NULL
            ORDER BY u.display_name COLLATE NOCASE ASC, u.id ASC
            """,
            tuple(sorted(visible)),
        ).fetchall()

    # Compute total active subtree size (direct + indirect reports) within visible org in O(N)
    children_by_mgr: Dict[int, List[int]] = defaultdict(list)
    for r in rows:
        mid = r["manager_id"]
        if mid is not None:
            children_by_mgr[int(mid)].append(int(r["id"]))

    subtree_memo: Dict[int, int] = {}

    def _subtree_size(uid: int) -> int:
        if uid in subtree_memo:
            return subtree_memo[uid]
        seen_local: Set[int] = set()
        stack = list(children_by_mgr.get(uid, ()))
        while stack:
            cur = stack.pop()
            if cur == uid or cur in seen_local:
                continue
            seen_local.add(cur)
            stack.extend(children_by_mgr.get(cur, ()))
        subtree_memo[uid] = len(seen_local)
        return len(seen_local)

    out: List[Dict[str, Any]] = []
    for r in rows:
        rcount = int(r["report_count"] or 0)
        if managers_only and rcount <= 0:
            continue
        mgr_name = str(r["manager_name"] or "")
        if q_lower:
            haystack = " ".join(
                [
                    str(r["display_name"] or ""),
                    str(r["job_title"] or ""),
                    str(r["email"] or ""),
                    mgr_name,
                ]
            ).lower()
            if q_lower not in haystack:
                continue
        uid = int(r["id"])
        scount = max(rcount, _subtree_size(uid))
        out.append(
            {
                "id": uid,
                "display_name": r["display_name"],
                "email": r["email"] or "",
                "job_title": r["job_title"] or "",
                "manager_id": r["manager_id"],
                "manager_name": mgr_name,
                "has_reports": rcount > 0,
                "report_count": rcount,
                "subtree_count": scount,
            }
        )
        if len(out) >= safe_limit:
            break
    return out
