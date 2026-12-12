"""Endorsement grants (append-only ledger writes routed through central authz policy)."""

from __future__ import annotations

import sqlite3
from typing import Any, Dict

from lc_engine import authz, perf_cache
from lc_engine.audit_log import record_security_event
from lc_engine.db import DB_LOCK, utc_now_iso
from lc_engine.errors import NotFoundError, ValidationError
from lc_engine.ledger.standings import level_to_x2, x2_to_level
from lc_engine.org import get_user_by_id
from lc_engine.packs import compute_skill_hash


def grant_endorsement(
    conn: sqlite3.Connection,
    learner_id: int,
    skill_id: str,
    level: Any,
    approver_id: int,
    catalog: Dict[str, Any],
    via_signoff_request: bool = False,
) -> Dict[str, Any]:
    if not isinstance(skill_id, str) or not skill_id.strip():
        raise ValidationError("skill_id is required.")
    sid = skill_id.strip()
    level_x2 = level_to_x2(level, allow_zero=False)

    now = utc_now_iso()
    with DB_LOCK:
        approver = get_user_by_id(conn, int(approver_id))
        authority = authz.require_can_endorse(
            conn,
            approver,
            int(learner_id),
            sid,
            level_x2,
            catalog,
            via_signoff_request=via_signoff_request,
        )
        skill_def = catalog.get("skills", {}).get(sid)
        if skill_def is None:
            raise NotFoundError(f"Skill '{sid}' not found in active curriculum.")
        if skill_def.get("disabled"):
            raise ValidationError(f"Skill '{sid}' is currently disabled.")
        skill_hash = compute_skill_hash(skill_def)

        if conn.in_transaction:
            cur = conn.execute(
                """
                INSERT INTO endorsements
                  (learner_id, skill_id, level_x2, approver_id, approver_authority, created_at, revoked_by_batch_id, skill_hash)
                VALUES (?, ?, ?, ?, ?, ?, NULL, ?)
                """,
                (int(learner_id), sid, level_x2, approver["id"], authority, now, skill_hash),
            )
            eid = int(cur.lastrowid)
            record_security_event(
                conn,
                "endorsement_recorded",
                actor_id=approver["id"],
                subject_id=int(learner_id),
                meta={
                    "skill_id": sid,
                    "level": x2_to_level(level_x2),
                    "authority": authority,
                    "endorsement_id": eid,
                },
            )
        else:
            with conn:
                cur = conn.execute(
                    """
                    INSERT INTO endorsements
                      (learner_id, skill_id, level_x2, approver_id, approver_authority, created_at, revoked_by_batch_id, skill_hash)
                    VALUES (?, ?, ?, ?, ?, ?, NULL, ?)
                    """,
                    (int(learner_id), sid, level_x2, approver["id"], authority, now, skill_hash),
                )
                eid = int(cur.lastrowid)
                record_security_event(
                    conn,
                    "endorsement_recorded",
                    actor_id=approver["id"],
                    subject_id=int(learner_id),
                    meta={
                        "skill_id": sid,
                        "level": x2_to_level(level_x2),
                        "authority": authority,
                        "endorsement_id": eid,
                    },
                )

    perf_cache.bump_endorsements(conn)
    return {
        "id": eid,
        "learner_id": int(learner_id),
        "skill_id": sid,
        "level": x2_to_level(level_x2),
        "approver_id": approver["id"],
        "approver_name": approver["display_name"],
        "approver_authority": authority,
        "created_at": now,
        "skill_hash": skill_hash,
    }
