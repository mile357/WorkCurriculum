"""Endorsement grants (append-only ledger writes) and eligible approver discovery."""

from __future__ import annotations

import sqlite3
from collections import defaultdict
from typing import Any, Dict, List

from lc_engine.auth import (
    ConflictError,
    ForbiddenError,
    NotFoundError,
    ValidationError,
    get_user_by_id,
    list_users_raw,
)
from lc_engine.db import DB_LOCK, utc_now_iso
from lc_engine.ledger.standings import (
    _evaluate_graph,
    _skill_is_unlocked_l4,
    get_learner_achieved_levels,
    level_to_x2,
    x2_to_level,
)


def grant_endorsement(
    conn: sqlite3.Connection,
    learner_id: int,
    skill_id: str,
    level: Any,
    approver_id: int,
    catalog: Dict[str, Any],
) -> Dict[str, Any]:
    if not isinstance(skill_id, str) or not skill_id.strip():
        raise ValidationError("skill_id is required.")
    sid = skill_id.strip()
    level_x2 = level_to_x2(level, allow_zero=False)

    skill_def = catalog.get("skills", {}).get(sid)
    if skill_def is None:
        raise NotFoundError(f"Skill '{sid}' not found in active curriculum.")
    if skill_def.get("disabled"):
        raise ValidationError(f"Skill '{sid}' is currently disabled.")

    now = utc_now_iso()
    with DB_LOCK:
        learner = get_user_by_id(conn, int(learner_id))
        if learner.get("archived_at") is not None:
            raise ConflictError("Cannot endorse an archived user.")
        approver = get_user_by_id(conn, int(approver_id))
        if approver.get("archived_at") is not None:
            raise ForbiddenError("Archived accounts cannot grant endorsements.")

        if approver["role"] == "admin":
            approver_was_admin = 1
        else:
            if approver["id"] == learner["id"]:
                raise ForbiddenError("Learners cannot endorse their own skills.")
            if level_x2 > 6:
                raise ForbiddenError("Levels above 3.0 (3.5 and 4.0) require an Admin.")
            approver_achieved = get_learner_achieved_levels(conn, approver["id"])
            approver_eval = _evaluate_graph(catalog, approver_achieved)
            if not _skill_is_unlocked_l4(approver_eval, sid):
                raise ForbiddenError(
                    "Peer approver must hold an active, unlocked Level 4.0 on this skill."
                )
            approver_was_admin = 0

        with conn:
            cur = conn.execute(
                """
                INSERT INTO endorsements
                  (learner_id, skill_id, level_x2, approver_id, approver_was_admin, created_at, revoked_by_batch_id)
                VALUES (?, ?, ?, ?, ?, ?, NULL)
                """,
                (learner["id"], sid, level_x2, approver["id"], approver_was_admin, now),
            )
            eid = cur.lastrowid

    return {
        "id": eid,
        "learner_id": learner["id"],
        "skill_id": sid,
        "level": x2_to_level(level_x2),
        "approver_id": approver["id"],
        "approver_name": approver["name"],
        "approver_was_admin": bool(approver_was_admin),
        "created_at": now,
    }


def get_eligible_approvers_by_skill(
    conn: sqlite3.Connection,
    learner_id: int,
    catalog: Dict[str, Any],
) -> Dict[str, List[Dict[str, Any]]]:
    users = [u for u in list_users_raw(conn) if not u.get("archived_at")]
    admins = [{"id": u["id"], "name": u["name"], "role": u["role"]} for u in users if u["role"] == "admin"]
    users_by_id = {u["id"]: u for u in users}

    with DB_LOCK:
        l4_candidates = conn.execute(
            """
            SELECT DISTINCT learner_id
            FROM endorsements
            WHERE level_x2 = 8 AND revoked_by_batch_id IS NULL AND learner_id != ?
            """,
            (learner_id,),
        ).fetchall()

    l4_peers_by_skill: Dict[str, List[Dict[str, Any]]] = defaultdict(list)
    for row in l4_candidates:
        cid = row["learner_id"]
        peer_user = users_by_id.get(cid)
        if not peer_user or peer_user["role"] != "learner":
            continue
        achieved = get_learner_achieved_levels(conn, cid)
        eval_res = _evaluate_graph(catalog, achieved)
        for sid in catalog.get("skills", {}):
            if _skill_is_unlocked_l4(eval_res, sid):
                l4_peers_by_skill[sid].append(
                    {"id": peer_user["id"], "name": peer_user["name"], "role": peer_user["role"]}
                )

    result: Dict[str, List[Dict[str, Any]]] = {}
    for sid in catalog.get("skills", {}):
        peers = sorted(l4_peers_by_skill.get(sid, []), key=lambda p: p["name"].lower())
        result[sid] = list(admins) + peers
    return result
