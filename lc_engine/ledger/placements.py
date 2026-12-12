"""Knowledge-check (placement quiz) submissions, strictly hard-clamped to Level 2.0."""

from __future__ import annotations

import json
import sqlite3
from typing import Any, Dict, List, Optional, Set, Tuple

from lc_engine.auth import (
    ConflictError,
    ForbiddenError,
    NotFoundError,
    ValidationError,
    get_user_by_id,
)
from lc_engine.db import DB_LOCK, utc_now_iso
from lc_engine.ledger.standings import get_learner_achieved_levels, level_to_x2, x2_to_level


def get_latest_placement_submission(
    conn: sqlite3.Connection,
    learner_id: int,
    domain_id: str,
) -> Optional[Dict[str, Any]]:
    with DB_LOCK:
        row = conn.execute(
            """
            SELECT id, learner_id, domain_id, proposals_json, status, created_at, reviewed_at
            FROM placement_submissions
            WHERE learner_id = ? AND domain_id = ?
            ORDER BY id DESC
            LIMIT 1
            """,
            (learner_id, domain_id),
        ).fetchone()
    if row is None:
        return None
    try:
        proposals = json.loads(row["proposals_json"])
    except (TypeError, ValueError):
        proposals = []
    return {
        "id": row["id"],
        "learner_id": row["learner_id"],
        "domain_id": row["domain_id"],
        "proposals": proposals if isinstance(proposals, list) else [],
        "status": row["status"],
        "created_at": row["created_at"],
        "reviewed_at": row["reviewed_at"],
    }


def submit_placement_quiz(
    conn: sqlite3.Connection,
    learner_id: int,
    domain_id: str,
    proposals: Any,
    catalog: Dict[str, Any],
    confirmed_by_admin_id: Optional[int] = None,
) -> Dict[str, Any]:
    if domain_id not in catalog.get("domains", {}):
        raise NotFoundError(f"Domain '{domain_id}' not found.")
    if not isinstance(proposals, list) or len(proposals) == 0:
        raise ValidationError("proposals must be a non-empty list.")

    learner = get_user_by_id(conn, int(learner_id))
    if learner.get("archived_at") is not None:
        raise ConflictError("Cannot submit placement quizzes for an archived user.")

    confirmed_admin: Optional[Dict[str, Any]] = None
    if confirmed_by_admin_id is not None:
        confirmed_admin = get_user_by_id(conn, int(confirmed_by_admin_id))
        if confirmed_admin.get("archived_at") is not None or confirmed_admin["role"] != "admin":
            raise ForbiddenError("Only an Org Admin can immediately confirm knowledge checks.")

    skills_map = catalog.get("skills", {})
    cleaned: List[Dict[str, Any]] = []
    cleaned_x2: List[Tuple[str, int]] = []
    seen: Set[str] = set()
    for item in proposals:
        if not isinstance(item, dict):
            raise ValidationError("Each proposal must be an object.")
        sid = str(item.get("skill_id", "")).strip()
        if not sid or sid not in skills_map:
            raise ValidationError(f"Unknown skill_id in proposals: '{sid}'.")
        if skills_map[sid].get("domain_id") != domain_id:
            raise ValidationError(f"Skill '{sid}' does not belong to domain '{domain_id}'.")
        if sid in seen:
            continue
        seen.add(sid)
        raw_x2 = level_to_x2(item.get("proposed_level", 0.0), allow_zero=True)
        # Strict Level 2.0 hard clamp for placement quizzes (level_x2 <= 4)
        clamped_x2 = min(raw_x2, 4)
        clamped_level = x2_to_level(clamped_x2)
        entry: Dict[str, Any] = {"skill_id": sid, "proposed_level": clamped_level}
        if item.get("score") is not None:
            score_str = str(item["score"]).strip()
            if score_str:
                entry["score"] = score_str
        if "safety_review_required" in item and item["safety_review_required"] is not None:
            entry["safety_review_required"] = bool(item["safety_review_required"])
        cleaned.append(entry)
        cleaned_x2.append((sid, clamped_x2))

    now = utc_now_iso()
    payload = json.dumps(cleaned)
    with DB_LOCK:
        with conn:
            # At most one pending approval per (learner, domain): replace any prior pending submission
            conn.execute(
                """
                DELETE FROM placement_submissions
                WHERE learner_id = ? AND domain_id = ? AND status = 'pending'
                """,
                (learner_id, domain_id),
            )
            if confirmed_admin is not None:
                cur = conn.execute(
                    """
                    INSERT INTO placement_submissions
                      (learner_id, domain_id, proposals_json, status, created_at, reviewed_by_admin_id, reviewed_at)
                    VALUES (?, ?, ?, 'reviewed', ?, ?, ?)
                    """,
                    (learner_id, domain_id, payload, now, confirmed_admin["id"], now),
                )
                sub_id = cur.lastrowid
                for sid, clamped_x2 in cleaned_x2:
                    if clamped_x2 > 0:
                        conn.execute(
                            """
                            INSERT INTO endorsements
                              (learner_id, skill_id, level_x2, approver_id, approver_was_admin, created_at, revoked_by_batch_id)
                            VALUES (?, ?, ?, ?, 1, ?, NULL)
                            """,
                            (learner_id, sid, clamped_x2, confirmed_admin["id"], now),
                        )
            else:
                cur = conn.execute(
                    """
                    INSERT INTO placement_submissions
                      (learner_id, domain_id, proposals_json, status, created_at)
                    VALUES (?, ?, ?, 'pending', ?)
                    """,
                    (learner_id, domain_id, payload, now),
                )
                sub_id = cur.lastrowid

    if confirmed_admin is not None:
        return {
            "id": sub_id,
            "learner_id": learner_id,
            "domain_id": domain_id,
            "proposals": cleaned,
            "status": "reviewed",
            "created_at": now,
            "reviewed_by_admin_id": confirmed_admin["id"],
            "reviewed_at": now,
        }

    return {
        "id": sub_id,
        "learner_id": learner_id,
        "domain_id": domain_id,
        "proposals": cleaned,
        "status": "pending",
        "created_at": now,
    }


def list_pending_placements(conn: sqlite3.Connection, catalog: Dict[str, Any]) -> List[Dict[str, Any]]:
    with DB_LOCK:
        rows = conn.execute(
            """
            SELECT p.*, u.name AS learner_name
            FROM placement_submissions p
            JOIN users u ON u.id = p.learner_id
            WHERE p.status = 'pending'
            ORDER BY p.created_at ASC, p.id ASC
            """
        ).fetchall()

    # Keep only the newest pending row per (learner_id, domain_id) in memory without writing on GET.
    latest_by_pair: Dict[Tuple[int, str], sqlite3.Row] = {}
    for r in rows:
        latest_by_pair[(r["learner_id"], r["domain_id"])] = r
    deduped_rows = sorted(latest_by_pair.values(), key=lambda r: (r["created_at"], r["id"]))

    domains_map = catalog.get("domains", {})
    skills_map = catalog.get("skills", {})
    achieved_cache: Dict[int, Dict[str, float]] = {}
    out: List[Dict[str, Any]] = []
    for r in deduped_rows:
        did = r["domain_id"]
        d_def = domains_map.get(did, {})
        lid = r["learner_id"]
        if lid not in achieved_cache:
            achieved_cache[lid] = get_learner_achieved_levels(conn, lid)
        achieved_map = achieved_cache[lid]
        try:
            raw_proposals = json.loads(r["proposals_json"])
        except (TypeError, ValueError):
            raw_proposals = []
        if not isinstance(raw_proposals, list):
            raw_proposals = []
        enriched = []
        for p in raw_proposals:
            sid = p["skill_id"]
            s_def = skills_map.get(sid, {})
            prop_out: Dict[str, Any] = {
                "skill_id": sid,
                "skill_name": s_def.get("name", sid),
                "proposed_level": min(float(p["proposed_level"]), 2.0),
                "current_level": achieved_map.get(sid, 0.0),
                "safety_review_required": bool(p.get("safety_review_required", False)),
            }
            if p.get("score") is not None:
                prop_out["score"] = p["score"]
            enriched.append(prop_out)
        out.append(
            {
                "id": r["id"],
                "learner_id": r["learner_id"],
                "learner_name": r["learner_name"],
                "domain_id": did,
                "domain_name": d_def.get("name", did),
                "proposals": enriched,
                "status": r["status"],
                "created_at": r["created_at"],
            }
        )
    return out


def review_placement_submission(
    conn: sqlite3.Connection,
    submission_id: int,
    admin_id: int,
    decisions: Any,
    catalog: Dict[str, Any],
) -> Dict[str, Any]:
    if not isinstance(decisions, list):
        raise ValidationError("decisions must be a list.")

    with DB_LOCK:
        row = conn.execute(
            "SELECT * FROM placement_submissions WHERE id = ?",
            (submission_id,),
        ).fetchone()
    if row is None:
        raise NotFoundError("Placement submission not found.")
    if row["status"] != "pending":
        raise ConflictError("Placement submission has already been reviewed.")

    skills_map = catalog.get("skills", {})
    sub_domain_id = row["domain_id"]
    validated_decisions: List[Tuple[str, int]] = []
    seen_sids: Set[str] = set()
    for item in decisions:
        if not isinstance(item, dict):
            raise ValidationError("Each decision must be an object.")
        sid = str(item.get("skill_id", "")).strip()
        if not sid or sid not in skills_map:
            raise ValidationError(f"Unknown skill_id in decisions: '{sid}'.")
        if skills_map[sid].get("domain_id") != sub_domain_id:
            raise ValidationError(f"Skill '{sid}' does not belong to domain '{sub_domain_id}'.")
        if sid in seen_sids:
            continue
        seen_sids.add(sid)
        x2 = level_to_x2(item.get("approved_level", 0.0), allow_zero=True)
        validated_decisions.append((sid, x2))

    now = utc_now_iso()
    created_count = 0
    with DB_LOCK:
        # Re-check status inside lock to avoid concurrent double-review or concurrent replacement
        fresh = conn.execute(
            "SELECT status, learner_id FROM placement_submissions WHERE id = ?",
            (submission_id,),
        ).fetchone()
        if fresh is None:
            raise NotFoundError("Placement submission not found or was replaced by a newer submission.")
        if fresh["status"] != "pending":
            raise ConflictError("Placement submission has already been reviewed.")
        with conn:
            for sid, x2 in validated_decisions:
                if x2 > 0:
                    conn.execute(
                        """
                        INSERT INTO endorsements
                          (learner_id, skill_id, level_x2, approver_id, approver_was_admin, created_at, revoked_by_batch_id)
                        VALUES (?, ?, ?, ?, 1, ?, NULL)
                        """,
                        (fresh["learner_id"], sid, x2, admin_id, now),
                    )
                    created_count += 1
            conn.execute(
                """
                UPDATE placement_submissions
                SET status = 'reviewed', reviewed_by_admin_id = ?, reviewed_at = ?
                WHERE id = ?
                """,
                (admin_id, now, submission_id),
            )

    return {
        "submission": {
            "id": submission_id,
            "learner_id": row["learner_id"],
            "domain_id": row["domain_id"],
            "status": "reviewed",
            "reviewed_by_admin_id": admin_id,
            "reviewed_at": now,
        },
        "endorsements_created": created_count,
    }
