"""Text-free member-initiated sign-off requests (`signoff_requests`) with 14-day expiry."""

from __future__ import annotations

import sqlite3
from datetime import datetime, timedelta, timezone
from typing import Any, Callable, Dict, List, Optional

from lc_engine import authz
from lc_engine.audit_log import record_security_event
from lc_engine.db import DB_LOCK, utc_now_iso
from lc_engine.errors import ConflictError, ForbiddenError, NotFoundError, ValidationError
from lc_engine.ledger.endorsements import grant_endorsement
from lc_engine.ledger.standings import get_learner_achieved_levels, level_to_x2, x2_to_level
from lc_engine.org import get_ancestor_ids, get_user_by_id

SIGNOFF_REQUEST_TTL_DAYS = 14


def expire_stale_signoff_requests(conn: sqlite3.Connection) -> int:
    now = utc_now_iso()
    with DB_LOCK:
        with conn:
            cur = conn.execute(
                """
                UPDATE signoff_requests
                SET status = 'expired', resolved_at = ?
                WHERE status = 'pending' AND expires_at <= ?
                """,
                (now, now),
            )
            return int(cur.rowcount or 0)


def create_signoff_request(
    conn: sqlite3.Connection,
    learner_id: int,
    skill_id: Any,
    target_level: Any,
    approver_id: Any,
    catalog: Dict[str, Any],
) -> Dict[str, Any]:
    if not isinstance(skill_id, str) or not skill_id.strip():
        raise ValidationError("skill_id is required.")
    sid = skill_id.strip()
    skill_def = catalog.get("skills", {}).get(sid)
    if skill_def is None:
        raise NotFoundError(f"Skill '{sid}' not found.")
    if skill_def.get("disabled"):
        raise ValidationError(f"Skill '{sid}' is currently disabled.")

    target_x2 = level_to_x2(target_level, allow_zero=False)
    try:
        aid = int(approver_id)
    except (TypeError, ValueError) as exc:
        raise ValidationError("Invalid approver_id.") from exc
    lid = int(learner_id)
    if aid == lid:
        raise ForbiddenError("You cannot request a sign-off from yourself.")

    with DB_LOCK:
        approver_row = conn.execute(
            "SELECT * FROM users WHERE id = ?", (aid,)
        ).fetchone()
        if approver_row is None or approver_row["archived_at"] is not None:
            raise ForbiddenError("That colleague cannot be requested for this skill.")

        approver = get_user_by_id(conn, aid)
        ancestors = get_ancestor_ids(conn, lid)
        is_line_or_admin = bool(aid in ancestors or approver.get("is_super_admin"))
        if not is_line_or_admin and not approver.get("mentor_listing_opt_in"):
            # Check opt-in BEFORE checking L4 mastery so hidden L4 holders cannot be enumerated.
            raise ForbiddenError("That colleague cannot be requested for this skill.")

        allowed, authority, _ = authz.can_endorse(
            conn, approver, lid, sid, target_x2, catalog, via_signoff_request=True
        )
        if not allowed or authority is None:
            raise ForbiddenError("That colleague cannot be requested for this skill.")

        now_dt = datetime.now(timezone.utc)
        now_iso = now_dt.strftime("%Y-%m-%dT%H:%M:%SZ")
        exp_iso = (now_dt + timedelta(days=SIGNOFF_REQUEST_TTL_DAYS)).strftime("%Y-%m-%dT%H:%M:%SZ")

        with conn:
            # Supersede any previous open request on the same (learner_id, skill_id)
            conn.execute(
                """
                UPDATE signoff_requests
                SET status = 'cancelled', resolved_at = ?
                WHERE learner_id = ? AND skill_id = ? AND status = 'pending'
                """,
                (now_iso, lid, sid),
            )
            cur = conn.execute(
                """
                INSERT INTO signoff_requests
                  (learner_id, skill_id, target_level_x2, approver_id, status, created_at, expires_at)
                VALUES (?, ?, ?, ?, 'pending', ?, ?)
                """,
                (lid, sid, target_x2, aid, now_iso, exp_iso),
            )
            rid = int(cur.lastrowid)
            record_security_event(
                conn,
                "signoff_request_created",
                actor_id=lid,
                subject_id=aid,
                meta={"request_id": rid, "skill_id": sid, "target_level": x2_to_level(target_x2)},
            )

    return {
        "id": rid,
        "learner_id": lid,
        "skill_id": sid,
        "target_level": x2_to_level(target_x2),
        "approver_id": aid,
        "approver_name": approver["display_name"],
        "status": "pending",
        "created_at": now_iso,
        "expires_at": exp_iso,
    }


def list_signoff_requests(
    conn: sqlite3.Connection,
    viewer_id: int,
    catalog: Dict[str, Any],
    catalog_resolver: Optional[Callable[[int], Dict[str, Any]]] = None,
) -> Dict[str, List[Dict[str, Any]]]:
    """Return {incoming, outgoing} pending requests for viewer (single-skill criteria on incoming)."""
    expire_stale_signoff_requests(conn)
    vid = int(viewer_id)
    now = utc_now_iso()
    skills_map = catalog.get("skills", {})
    domains_map = catalog.get("domains", {})

    with DB_LOCK:
        in_rows = conn.execute(
            """
            SELECT sr.*, lu.display_name AS learner_name
            FROM signoff_requests sr
            JOIN users lu ON lu.id = sr.learner_id
            WHERE sr.approver_id = ? AND sr.status = 'pending' AND sr.expires_at > ?
              AND lu.archived_at IS NULL
            ORDER BY sr.created_at DESC, sr.id DESC
            """,
            (vid, now),
        ).fetchall()
        out_rows = conn.execute(
            """
            SELECT sr.*, au.display_name AS approver_name
            FROM signoff_requests sr
            JOIN users au ON au.id = sr.approver_id
            WHERE sr.learner_id = ? AND sr.status = 'pending' AND sr.expires_at > ?
              AND au.archived_at IS NULL
            ORDER BY sr.created_at DESC, sr.id DESC
            """,
            (vid, now),
        ).fetchall()

    achieved_cache: Dict[int, Dict[str, float]] = {}
    cat_cache: Dict[int, Dict[str, Any]] = {}
    viewer_user = get_user_by_id(conn, vid)
    viewer_is_super_admin = bool(viewer_user.get("is_super_admin"))
    incoming: List[Dict[str, Any]] = []
    for r in in_rows:
        lid = int(r["learner_id"])
        sid = r["skill_id"]
        if catalog_resolver is not None:
            if lid not in cat_cache:
                cat_cache[lid] = catalog_resolver(lid)
            l_cat = cat_cache[lid]
        else:
            l_cat = catalog
        s_def = (l_cat.get("skills") or {}).get(sid)
        if s_def is None:
            continue
        if lid not in achieved_cache:
            achieved_cache[lid] = get_learner_achieved_levels(conn, lid)
        did = str(s_def.get("domain_id") or "")
        d_def = (l_cat.get("domains") or {}).get(did, {})
        ancestors = get_ancestor_ids(conn, lid)
        is_line_or_admin = bool(vid in ancestors or viewer_is_super_admin)
        relation = "line" if is_line_or_admin else "mentor"
        max_level = 4.0 if is_line_or_admin else 3.0
        incoming.append(
            {
                "id": r["id"],
                "learner_id": lid,
                "learner_name": r["learner_name"],
                "skill_id": sid,
                "skill_name": s_def.get("name", sid),
                "domain_id": did,
                "domain_name": d_def.get("name", did),
                "skill_type": s_def.get("skill_type") or "capability",
                "scale": s_def.get("scale", {}),
                "current_level": achieved_cache[lid].get(sid, 0.0),
                "target_level": x2_to_level(r["target_level_x2"]),
                "relation": relation,
                "max_level": max_level,
                "status": r["status"],
                "created_at": r["created_at"],
                "expires_at": r["expires_at"],
            }
        )

    outgoing: List[Dict[str, Any]] = []
    for r in out_rows:
        sid = r["skill_id"]
        s_def = skills_map.get(sid, {})
        outgoing.append(
            {
                "id": r["id"],
                "learner_id": r["learner_id"],
                "skill_id": sid,
                "skill_name": s_def.get("name", sid),
                "target_level": x2_to_level(r["target_level_x2"]),
                "approver_id": r["approver_id"],
                "approver_name": r["approver_name"],
                "status": r["status"],
                "created_at": r["created_at"],
                "expires_at": r["expires_at"],
            }
        )

    return {"incoming": incoming, "outgoing": outgoing}


def resolve_signoff_request(
    conn: sqlite3.Connection,
    request_id: int,
    actor_id: int,
    action: Any,
    catalog: Dict[str, Any],
    level: Any = None,
) -> Dict[str, Any]:
    clean_action = str(action or "").strip().lower()
    if clean_action not in ("approve", "adjust", "decline"):
        raise ValidationError("action must be 'approve', 'adjust', or 'decline'.")

    rid = int(request_id)
    aid = int(actor_id)
    now = utc_now_iso()

    with DB_LOCK:
        actor_row = conn.execute("SELECT is_super_admin FROM users WHERE id = ?", (aid,)).fetchone()
        actor_is_admin = bool(actor_row and int(actor_row["is_super_admin"]) == 1)
        row = conn.execute("SELECT * FROM signoff_requests WHERE id = ?", (rid,)).fetchone()
        if row is None:
            if actor_is_admin:
                raise NotFoundError("Sign-off request not found.")
            raise ForbiddenError("Only the addressed approver can resolve this sign-off request.")
        if int(row["approver_id"]) != aid:
            raise ForbiddenError("Only the addressed approver can resolve this sign-off request.")
        if row["status"] != "pending":
            raise ConflictError("Sign-off request has already been resolved.")
        if row["expires_at"] <= now:
            with conn:
                conn.execute(
                    "UPDATE signoff_requests SET status = 'expired', resolved_at = ? WHERE id = ?",
                    (now, rid),
                )
            raise ConflictError("Sign-off request has expired.")

        if clean_action == "decline":
            with conn:
                conn.execute(
                    "UPDATE signoff_requests SET status = 'declined', resolved_at = ? WHERE id = ?",
                    (now, rid),
                )
                record_security_event(
                    conn,
                    "signoff_request_declined",
                    actor_id=aid,
                    subject_id=int(row["learner_id"]),
                    meta={"request_id": rid, "skill_id": row["skill_id"]},
                )
            return {
                "request": {
                    "id": rid,
                    "learner_id": row["learner_id"],
                    "skill_id": row["skill_id"],
                    "target_level": x2_to_level(row["target_level_x2"]),
                    "status": "declined",
                    "resolved_at": now,
                },
                "endorsement": None,
            }

        final_level = x2_to_level(row["target_level_x2"]) if level is None else level
        if clean_action == "adjust" and level is None:
            raise ValidationError("level is required when action is 'adjust'.")

        with conn:
            endorsement = grant_endorsement(
                conn,
                int(row["learner_id"]),
                str(row["skill_id"]),
                final_level,
                aid,
                catalog,
                via_signoff_request=True,
            )
            conn.execute(
                """
                UPDATE signoff_requests
                SET status = 'approved', resolved_at = ?, endorsement_id = ?
                WHERE id = ?
                """,
                (now, endorsement["id"], rid),
            )
            record_security_event(
                conn,
                "signoff_request_approved",
                actor_id=aid,
                subject_id=int(row["learner_id"]),
                meta={"request_id": rid, "skill_id": row["skill_id"], "level": endorsement["level"]},
            )

    return {
        "request": {
            "id": rid,
            "learner_id": row["learner_id"],
            "skill_id": row["skill_id"],
            "target_level": x2_to_level(row["target_level_x2"]),
            "status": "approved",
            "resolved_at": now,
            "endorsement_id": endorsement["id"],
        },
        "endorsement": endorsement,
    }


def cancel_signoff_request(
    conn: sqlite3.Connection, request_id: int, actor_id: int
) -> Dict[str, Any]:
    rid = int(request_id)
    aid = int(actor_id)
    now = utc_now_iso()
    with DB_LOCK:
        actor_row = conn.execute("SELECT is_super_admin FROM users WHERE id = ?", (aid,)).fetchone()
        actor_is_admin = bool(actor_row and int(actor_row["is_super_admin"]) == 1)
        row = conn.execute("SELECT * FROM signoff_requests WHERE id = ?", (rid,)).fetchone()
        if row is None:
            if actor_is_admin:
                raise NotFoundError("Sign-off request not found.")
            raise ForbiddenError("Only the requester can cancel this sign-off request.")
        if int(row["learner_id"]) != aid:
            raise ForbiddenError("Only the requester can cancel this sign-off request.")
        if row["status"] != "pending":
            raise ConflictError("Only pending sign-off requests can be cancelled.")
        with conn:
            conn.execute(
                "UPDATE signoff_requests SET status = 'cancelled', resolved_at = ? WHERE id = ?",
                (now, rid),
            )
            record_security_event(
                conn,
                "signoff_request_cancelled",
                actor_id=aid,
                subject_id=int(row["approver_id"]),
                meta={"request_id": rid, "skill_id": row["skill_id"]},
            )
    return {"ok": True, "id": rid, "status": "cancelled", "resolved_at": now}
