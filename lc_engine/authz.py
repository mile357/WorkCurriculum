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
from lc_engine.errors import ConflictError, ForbiddenError, NotFoundError, ValidationError
from lc_engine.org import get_ancestor_ids, get_descendant_ids


def _is_active_user(user: Optional[Mapping[str, Any]]) -> bool:
    return bool(user and user.get("id") is not None and user.get("archived_at") is None)


def can_manage_curriculum(viewer: Optional[Mapping[str, Any]]) -> bool:
    return _is_active_user(viewer) and bool(
        viewer.get("is_super_admin") or viewer.get("can_author_curricula")  # type: ignore[union-attr]
    )


def can_admin_org(viewer: Optional[Mapping[str, Any]]) -> bool:
    return _is_active_user(viewer) and bool(viewer.get("is_super_admin"))  # type: ignore[union-attr]


def _is_active_user_id(conn: sqlite3.Connection, user_id: int) -> bool:
    with DB_LOCK:
        row = conn.execute(
            "SELECT 1 FROM users WHERE id = ? AND archived_at IS NULL",
            (int(user_id),),
        ).fetchone()
    return row is not None


def can_author_individual_pack(
    conn: sqlite3.Connection,
    viewer: Optional[Mapping[str, Any]],
    owner_user_id: int,
) -> bool:
    """True iff active viewer is Super Admin or an ancestor Line Manager of active `owner_user_id`.

    Strictly False for `can_author_curricula` without Super Admin or Line Manager authority!
    """
    if not _is_active_user(viewer):
        return False
    assert viewer is not None
    try:
        oid = int(owner_user_id)
    except (TypeError, ValueError):
        return False
    if not _is_active_user_id(conn, oid):
        return False
    if viewer.get("is_super_admin"):
        return True
    return oid in get_descendant_ids(conn, int(viewer["id"]))


def can_view_individual_pack(
    conn: sqlite3.Connection,
    viewer: Optional[Mapping[str, Any]],
    owner_user_id: int,
) -> bool:
    """True iff viewer may view `owner_user_id`'s progress (self, ancestor line manager, active grant, or Super Admin)."""
    if not _is_active_user(viewer):
        return False
    try:
        oid = int(owner_user_id)
    except (TypeError, ValueError):
        return False
    return can_view_progress(conn, viewer, oid)


def can_assign_pack(
    conn: sqlite3.Connection,
    viewer: Optional[Mapping[str, Any]],
    target_type: str,
    target_user_id: Optional[int],
) -> bool:
    """Authorize assigning or revoking a DB pack to 'org', 'user', or 'subtree'."""
    if not _is_active_user(viewer):
        return False
    assert viewer is not None
    ttype = str(target_type or "").strip()
    if ttype == "org":
        return can_manage_curriculum(viewer)
    if ttype in ("user", "subtree"):
        if target_user_id is None:
            return False
        try:
            tid = int(target_user_id)
        except (TypeError, ValueError):
            return False
        if not _is_active_user_id(conn, tid):
            return False
        if viewer.get("is_super_admin"):
            return True
        return tid in get_descendant_ids(conn, int(viewer["id"]))
    return False


def is_skill_peer_mentorable(
    skill_id: str, skill_def: Optional[Mapping[str, Any]] = None
) -> bool:
    """Return False for individual (`ind-*`) tracks or skills with `peer_mentorable: false`."""
    if str(skill_id or "").startswith("ind-"):
        return False
    if isinstance(skill_def, Mapping):
        if skill_def.get("is_individual") is True:
            return False
        if skill_def.get("peer_mentorable") is False:
            return False
    return True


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

    from lc_engine.perf_cache import eval_peer_graph_cached

    achieved = get_learner_achieved_levels(conn, user_id)
    if float(achieved.get(skill_id, 0.0)) < 4.0:
        return False
    eval_res = eval_peer_graph_cached(catalog, achieved)
    return _skill_is_unlocked_l4(eval_res, skill_id)


def _check_endorse_pre_catalog(
    conn: sqlite3.Connection,
    approver: Optional[Mapping[str, Any]],
    learner_id: int,
    skill_id: str,
    level_x2: int,
    via_signoff_request: bool = False,
) -> Tuple[bool, Optional[str], Optional[str], str]:
    """Validate approver/learner status and endorsement relationship BEFORE inspecting learner's catalog.

    Returns `(ok, tentative_authority, error_kind, reason)` so unauthorized callers receive a
    uniform `403 ForbiddenError` whether `skill_id` exists in the learner's catalog or not.
    """
    if not _is_active_user(approver):
        return (
            False,
            None,
            "forbidden",
            "Archived or unauthenticated accounts cannot grant endorsements.",
        )
    assert approver is not None
    aid = int(approver["id"])
    lid = int(learner_id)

    if aid == lid:
        return False, None, "forbidden", "Self-sign-off is not allowed."

    if level_x2 < 1 or level_x2 > 8:
        return False, None, "validation", "Level must be between 0.5 and 4.0."

    with DB_LOCK:
        learner_row = conn.execute(
            "SELECT id, archived_at FROM users WHERE id = ?", (lid,)
        ).fetchone()
    if learner_row is None:
        if approver.get("is_super_admin"):
            return False, None, "not_found", "Learner not found."
        return False, None, "forbidden", "Not authorized to endorse this skill."

    ancestors = get_ancestor_ids(conn, lid)
    is_line = aid in ancestors
    is_admin = bool(approver.get("is_super_admin"))

    if not is_line and not is_admin:
        if str(skill_id or "").startswith("ind-"):
            return False, None, "forbidden", "Peer sign-off is not enabled on this skill."
        if level_x2 > 6:
            return (
                False,
                None,
                "forbidden",
                "Levels above 3.0 (3.5 and 4.0) require a Manager or Org Admin.",
            )
        if not via_signoff_request:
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
            if has_open_req is None:
                return (
                    False,
                    None,
                    "forbidden",
                    "Peer Mentors may only endorse up to 3.0 via an open sign-off request from the member.",
                )
        tentative_authority = "peer"
    else:
        tentative_authority = "line" if is_line else "guide"

    if learner_row["archived_at"] is not None:
        return False, None, "conflict", "Cannot endorse an archived user."

    return True, tentative_authority, None, ""


def require_endorse_pre_catalog(
    conn: sqlite3.Connection,
    approver: Optional[Mapping[str, Any]],
    learner_id: int,
    skill_id: str,
    level_x2: int,
    via_signoff_request: bool = False,
) -> str:
    """Enforce pre-catalog endorsement authority and raise appropriate AppError before catalog lookup."""
    ok, tentative_authority, err_kind, reason = _check_endorse_pre_catalog(
        conn,
        approver,
        learner_id,
        skill_id,
        level_x2,
        via_signoff_request=via_signoff_request,
    )
    if not ok or tentative_authority is None:
        if err_kind == "not_found":
            raise NotFoundError(reason or "Learner not found.")
        if err_kind == "conflict":
            raise ConflictError(reason or "Cannot endorse an archived user.")
        if err_kind == "validation":
            raise ValidationError(reason or "Invalid endorsement parameters.")
        raise ForbiddenError(reason or "Not authorized to endorse this skill.")
    return tentative_authority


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
    ok, tentative_authority, _err_kind, reason = _check_endorse_pre_catalog(
        conn,
        approver,
        learner_id,
        skill_id,
        level_x2,
        via_signoff_request=via_signoff_request,
    )
    if not ok or tentative_authority is None:
        return False, None, reason

    # Only inspect learner's catalog AFTER confirming authority or an open pending request.
    skill_def = catalog.get("skills", {}).get(skill_id)
    if skill_def is None:
        return False, None, f"Skill '{skill_id}' not found."

    if tentative_authority in ("line", "guide"):
        return True, tentative_authority, ""

    assert approver is not None
    aid = int(approver["id"])
    if not is_skill_peer_mentorable(skill_id, skill_def):
        return False, None, "Peer sign-off is not enabled on this skill."
    if not _user_holds_unlocked_l4(conn, aid, skill_id, catalog):
        return (
            False,
            None,
            "Peer approver must hold an active, unlocked Level 4.0 on this skill.",
        )
    return True, "peer", ""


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
    tentative_authority = require_endorse_pre_catalog(
        conn,
        approver,
        learner_id,
        skill_id,
        level_x2,
        via_signoff_request=via_signoff_request,
    )

    skill_def = catalog.get("skills", {}).get(skill_id)
    if skill_def is None:
        raise NotFoundError(f"Skill '{skill_id}' not found in active curriculum.")
    if skill_def.get("disabled"):
        raise ValidationError(f"Skill '{skill_id}' is currently disabled.")

    if tentative_authority in ("line", "guide"):
        return tentative_authority

    assert approver is not None
    aid = int(approver["id"])
    if not is_skill_peer_mentorable(skill_id, skill_def):
        raise ForbiddenError("Peer sign-off is not enabled on this skill.")
    if not _user_holds_unlocked_l4(conn, aid, skill_id, catalog):
        raise ForbiddenError(
            "Peer approver must hold an active, unlocked Level 4.0 on this skill."
        )
    return "peer"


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
        get_learners_achieved_levels_batch,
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
    skills_map = catalog.get("skills") or {}
    mentorable_skill_set = {
        sk_id for sk_id, s_def in skills_map.items() if is_skill_peer_mentorable(sk_id, s_def)
    }

    candidate_ids = [
        int(lr["learner_id"])
        for lr in l4_rows
        if int(lr["learner_id"]) in users_by_id
    ]
    achieved_by_candidate = get_learners_achieved_levels_batch(conn, candidate_ids)

    for cid in candidate_ids:
        u = users_by_id[cid]
        achieved = achieved_by_candidate.get(cid, {})
        l4_candidates = [
            sk_id
            for sk_id, lvl in achieved.items()
            if lvl >= 4.0 and sk_id in mentorable_skill_set
        ]
        if not l4_candidates:
            continue
        from lc_engine.perf_cache import eval_peer_graph_cached

        eval_res = eval_peer_graph_cached(catalog, achieved)
        for sk_id in l4_candidates:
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
    peer_ok = is_skill_peer_mentorable(skill_id, skill_def)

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
