"""Central deny-by-default authorization policy for WorkCurriculum.

Single source of truth for:
- `visible_subject_ids(conn, viewer)`
- `can_view_progress(conn, viewer, subject_id)`
- `can_view_single_skill(conn, viewer, subject_id, skill_id)`
- `can_endorse(conn, approver, learner_id, skill_id, level_x2, catalog, ...)`
- `can_manage_curriculum(viewer)`
- `can_admin_org(viewer)`
- `get_skill_approval_info(conn, viewer, subject_id, skill_id, catalog)`
"""

from __future__ import annotations

import sqlite3
from collections import defaultdict
from typing import Any, Dict, List, Mapping, Optional, Set, Tuple

from lc_engine.db import DB_LOCK, utc_now_iso
from lc_engine.errors import ConflictError, ForbiddenError, NotFoundError
from lc_engine.org import get_ancestor_ids, get_descendant_ids


def _is_active_user(user: Optional[Mapping[str, Any]]) -> bool:
    return bool(user and user.get("id") is not None and user.get("archived_at") is None)


def can_manage_curriculum(viewer: Optional[Mapping[str, Any]]) -> bool:
    return _is_active_user(viewer) and bool(
        viewer.get("is_super_admin") or viewer.get("can_author_curricula")  # type: ignore[union-attr]
    )


def can_admin_org(viewer: Optional[Mapping[str, Any]]) -> bool:
    return _is_active_user(viewer) and bool(viewer.get("is_super_admin"))  # type: ignore[union-attr]


def visible_subject_ids(conn: sqlite3.Connection, viewer: Optional[Mapping[str, Any]]) -> Set[int]:
    """Return all active user IDs whose progress `viewer` may inspect (always includes self)."""
    if not _is_active_user(viewer):
        return set()
    assert viewer is not None
    vid = int(viewer["id"])
    now = utc_now_iso()

    with DB_LOCK:
        if viewer.get("is_super_admin"):
            rows = conn.execute(
                "SELECT id FROM users WHERE archived_at IS NULL"
            ).fetchall()
            return {int(r[0]) for r in rows}

        visible: Set[int] = {vid}
        visible.update(get_descendant_ids(conn, vid))

        grant_rows = conn.execute(
            """
            SELECT g.subject_root_id, g.include_subtree
            FROM visibility_grants g
            JOIN users u ON u.id = g.subject_root_id
            WHERE g.viewer_id = ?
              AND g.revoked_at IS NULL
              AND g.expires_at > ?
              AND u.archived_at IS NULL
            """,
            (vid, now),
        ).fetchall()
        for gr in grant_rows:
            sroot = int(gr["subject_root_id"])
            visible.add(sroot)
            if int(gr["include_subtree"]) == 1:
                visible.update(get_descendant_ids(conn, sroot))
    return visible


def can_view_progress(
    conn: sqlite3.Connection, viewer: Optional[Mapping[str, Any]], subject_id: int
) -> bool:
    if not _is_active_user(viewer):
        return False
    return int(subject_id) in visible_subject_ids(conn, viewer)


def can_view_single_skill(
    conn: sqlite3.Connection,
    viewer: Optional[Mapping[str, Any]],
    subject_id: int,
    skill_id: str,
) -> bool:
    """True when viewer may see subject's full progress OR has an open pending signoff_request for this skill."""
    if not _is_active_user(viewer):
        return False
    assert viewer is not None
    if can_view_progress(conn, viewer, subject_id):
        return True
    vid = int(viewer["id"])
    sid = str(skill_id or "").strip()
    if not sid:
        return False
    now = utc_now_iso()
    with DB_LOCK:
        row = conn.execute(
            """
            SELECT 1
            FROM signoff_requests sr
            JOIN users lu ON lu.id = sr.learner_id
            WHERE sr.learner_id = ?
              AND sr.approver_id = ?
              AND sr.skill_id = ?
              AND sr.status = 'pending'
              AND sr.expires_at > ?
              AND lu.archived_at IS NULL
            LIMIT 1
            """,
            (int(subject_id), vid, sid, now),
        ).fetchone()
    return row is not None


def _user_holds_unlocked_l4(
    conn: sqlite3.Connection, user_id: int, skill_id: str, catalog: Dict[str, Any]
) -> bool:
    from lc_engine.ledger.standings import (
        _evaluate_graph,
        _skill_is_unlocked_l4,
        get_learner_achieved_levels,
    )

    achieved = get_learner_achieved_levels(conn, user_id)
    if float(achieved.get(skill_id, 0.0)) < 4.0:
        return False
    eval_res = _evaluate_graph(catalog, achieved)
    return _skill_is_unlocked_l4(eval_res, skill_id)


def can_endorse(
    conn: sqlite3.Connection,
    approver: Optional[Mapping[str, Any]],
    learner_id: int,
    skill_id: str,
    level_x2: int,
    catalog: Dict[str, Any],
    via_signoff_request: bool = False,
) -> Tuple[bool, Optional[str], str]:
    """Return `(allowed, approver_authority, denial_reason)` without mutating DB."""
    if not _is_active_user(approver):
        return False, None, "Archived or unauthenticated accounts cannot grant endorsements."
    assert approver is not None
    aid = int(approver["id"])
    lid = int(learner_id)

    if aid == lid:
        return False, None, "Self-sign-off is not allowed."

    if level_x2 < 1 or level_x2 > 8:
        return False, None, "Level must be between 0.5 and 4.0."

    skill_def = catalog.get("skills", {}).get(skill_id)
    if skill_def is None:
        return False, None, f"Skill '{skill_id}' not found."

    with DB_LOCK:
        learner_row = conn.execute(
            "SELECT id, archived_at FROM users WHERE id = ?", (lid,)
        ).fetchone()
    if learner_row is None:
        return False, None, "Learner account not found."
    if learner_row["archived_at"] is not None:
        return False, None, "Cannot endorse an archived user."

    ancestors = get_ancestor_ids(conn, lid)
    if aid in ancestors:
        return True, "line", ""

    if approver.get("is_super_admin"):
        return True, "guide", ""

    # Peer Mentor path
    if skill_def.get("peer_mentorable") is False:
        return False, None, "Peer sign-off is not enabled on this skill."
    if level_x2 > 6:
        return False, None, "Levels above 3.0 (3.5 and 4.0) require a Manager or Org Admin."
    if not _user_holds_unlocked_l4(conn, aid, skill_id, catalog):
        return (
            False,
            None,
            "Peer approver must hold an active, unlocked Level 4.0 on this skill.",
        )

    if via_signoff_request:
        return True, "peer", ""

    now = utc_now_iso()
    with DB_LOCK:
        has_open_req = conn.execute(
            """
            SELECT 1
            FROM signoff_requests
            WHERE learner_id = ? AND approver_id = ? AND skill_id = ?
              AND status = 'pending' AND expires_at > ?
            LIMIT 1
            """,
            (lid, aid, skill_id, now),
        ).fetchone()
    if has_open_req is not None:
        return True, "peer", ""

    return (
        False,
        None,
        "Peer Mentors may only endorse up to 3.0 via an open sign-off request from the member.",
    )


def require_can_endorse(
    conn: sqlite3.Connection,
    approver: Optional[Mapping[str, Any]],
    learner_id: int,
    skill_id: str,
    level_x2: int,
    catalog: Dict[str, Any],
    via_signoff_request: bool = False,
) -> str:
    """Enforce `can_endorse` and return `'guide'|'line'|'peer'`, raising appropriate AppError."""
    with DB_LOCK:
        learner_row = conn.execute(
            "SELECT id, archived_at FROM users WHERE id = ?", (int(learner_id),)
        ).fetchone()
    if learner_row is None:
        raise NotFoundError("Learner not found.")
    if learner_row["archived_at"] is not None:
        raise ConflictError("Cannot endorse an archived user.")

    allowed, authority, reason = can_endorse(
        conn,
        approver,
        learner_id,
        skill_id,
        level_x2,
        catalog,
        via_signoff_request=via_signoff_request,
    )
    if not allowed or authority is None:
        raise ForbiddenError(reason or "Not authorized to endorse this skill.")
    return authority


def build_skill_approval_context(
    conn: sqlite3.Connection,
    viewer: Mapping[str, Any],
    subject_id: int,
    catalog: Dict[str, Any],
) -> Dict[str, Any]:
    """Precompute per-request approval metadata so N skills cost O(opted-in mentors) total."""
    from lc_engine.ledger.standings import (
        _evaluate_graph,
        _skill_is_unlocked_l4,
        get_learner_achieved_levels,
        x2_to_level,
    )

    vid = int(viewer["id"])
    sid = int(subject_id)
    now = utc_now_iso()

    ancestors = get_ancestor_ids(conn, sid)
    with DB_LOCK:
        active_users = conn.execute(
            """
            SELECT id, display_name, is_super_admin, mentor_listing_opt_in
            FROM users
            WHERE archived_at IS NULL
            ORDER BY display_name COLLATE NOCASE ASC, id ASC
            """
        ).fetchall()
        l4_rows = conn.execute(
            """
            SELECT DISTINCT e.learner_id
            FROM endorsements e
            JOIN users u ON u.id = e.learner_id
            WHERE e.level_x2 = 8
              AND e.revoked_by_batch_id IS NULL
              AND e.learner_id != ?
              AND u.archived_at IS NULL
              AND (u.mentor_listing_opt_in = 1 OR u.id = ?)
            """,
            (sid, vid),
        ).fetchall()
        pending_reqs = conn.execute(
            """
            SELECT sr.id, sr.skill_id, sr.target_level_x2, sr.approver_id, sr.created_at,
                   au.display_name AS approver_name
            FROM signoff_requests sr
            JOIN users au ON au.id = sr.approver_id
            WHERE sr.learner_id = ? AND sr.status = 'pending' AND sr.expires_at > ?
              AND au.archived_at IS NULL
            ORDER BY sr.id DESC
            """,
            (sid, now),
        ).fetchall()

    users_by_id = {int(r["id"]): r for r in active_users}
    line_chips: List[Dict[str, Any]] = []
    line_ids: Set[int] = set()
    for anc_id in ancestors:
        u = users_by_id.get(anc_id)
        if u is not None and anc_id != sid:
            line_chips.append({"id": anc_id, "name": u["display_name"], "relation": "line"})
            line_ids.add(anc_id)

    # Break-glass Super Admin chips ONLY if subject has no active manager above them.
    if not line_chips:
        for r in active_users:
            uid = int(r["id"])
            if int(r["is_super_admin"]) == 1 and uid != sid and uid not in line_ids:
                line_chips.append({"id": uid, "name": r["display_name"], "relation": "line"})
                line_ids.add(uid)

    # Evaluate L4 status once per opted-in candidate (plus viewer if viewer holds any L4)
    opted_mentors_by_skill: Dict[str, List[Dict[str, Any]]] = defaultdict(list)
    viewer_l4_skills: Set[str] = set()
    skill_ids = list((catalog.get("skills") or {}).keys())

    for lr in l4_rows:
        cid = int(lr["learner_id"])
        u = users_by_id.get(cid)
        if u is None:
            continue
        achieved = get_learner_achieved_levels(conn, cid)
        eval_res = _evaluate_graph(catalog, achieved)
        for sk_id in skill_ids:
            if not _skill_is_unlocked_l4(eval_res, sk_id):
                continue
            if cid == vid:
                viewer_l4_skills.add(sk_id)
            if int(u["mentor_listing_opt_in"]) == 1 and cid != sid and cid not in line_ids:
                opted_mentors_by_skill[sk_id].append(
                    {"id": cid, "name": u["display_name"], "relation": "mentor"}
                )

    pending_by_skill: Dict[str, Dict[str, Any]] = {}
    pending_for_viewer_skills: Set[str] = set()
    for pr in pending_reqs:
        sk = pr["skill_id"]
        if int(pr["approver_id"]) == vid:
            pending_for_viewer_skills.add(sk)
        if sk not in pending_by_skill:
            pending_by_skill[sk] = {
                "id": pr["id"],
                "target_level": x2_to_level(pr["target_level_x2"]),
                "approver_id": pr["approver_id"],
                "approver_name": pr["approver_name"],
                "created_at": pr["created_at"],
            }

    viewer_is_line_or_admin = bool(
        vid != sid and (vid in ancestors or viewer.get("is_super_admin"))
    )
    viewer_can_view_subject = can_view_progress(conn, viewer, sid)

    return {
        "viewer_id": vid,
        "subject_id": sid,
        "line_chips": line_chips,
        "opted_mentors_by_skill": opted_mentors_by_skill,
        "viewer_l4_skills": viewer_l4_skills,
        "viewer_is_line_or_admin": viewer_is_line_or_admin,
        "viewer_can_view_subject": viewer_can_view_subject,
        "pending_by_skill": pending_by_skill,
        "pending_for_viewer_skills": pending_for_viewer_skills,
    }


def get_skill_approval_info(
    conn: sqlite3.Connection,
    viewer: Mapping[str, Any],
    subject_id: int,
    skill_id: str,
    catalog: Dict[str, Any],
    context: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    ctx = context or build_skill_approval_context(conn, viewer, subject_id, catalog)
    vid = ctx["viewer_id"]
    sid = ctx["subject_id"]
    skill_def = (catalog.get("skills") or {}).get(skill_id) or {}
    peer_ok = skill_def.get("peer_mentorable", True) is not False

    chips = list(ctx["line_chips"])
    if peer_ok:
        chips.extend(ctx["opted_mentors_by_skill"].get(skill_id, []))

    if vid == sid:
        viewer_can_approve = False
        viewer_max_level: Optional[float] = None
    elif ctx["viewer_is_line_or_admin"]:
        viewer_can_approve = True
        viewer_max_level = 4.0
    elif (
        peer_ok
        and skill_id in ctx["viewer_l4_skills"]
        and skill_id in ctx["pending_for_viewer_skills"]
    ):
        viewer_can_approve = True
        viewer_max_level = 3.0
    else:
        viewer_can_approve = False
        viewer_max_level = None

    return {
        "viewer_can_approve": viewer_can_approve,
        "viewer_max_level": viewer_max_level,
        "chips": chips,
        "pending_request": ctx["pending_by_skill"].get(skill_id),
    }
