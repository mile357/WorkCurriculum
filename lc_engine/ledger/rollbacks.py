"""Reversible rollback batches (single / pair), dry-run previews, undo, and the audit log."""

from __future__ import annotations

import sqlite3
from collections import defaultdict
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Set, Tuple

from lc_engine import perf_cache
from lc_engine.audit_log import record_security_event
from lc_engine.db import DB_LOCK, utc_now_iso
from lc_engine.errors import ConflictError, NotFoundError, ValidationError
from lc_engine.ledger.standings import (
    _evaluate_graph,
    _fetch_active_endorsements_for_learner,
    compute_skill_standing,
    x2_to_level,
)
from lc_engine.org import get_user_by_id


def _parse_iso_dt(value: Optional[str], field_name: str) -> Optional[datetime]:
    if value is None:
        return None
    raw = str(value).strip()
    if not raw:
        return None
    if len(raw) == 10 and raw[4] == "-" and raw[7] == "-":
        raw = f"{raw}T00:00:00Z"
    if raw.endswith("Z"):
        raw = raw[:-1] + "+00:00"
    try:
        dt = datetime.fromisoformat(raw)
    except ValueError as exc:
        raise ValidationError(f"Invalid ISO timestamp for {field_name}.") from exc
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def _select_rollback_endorsements(
    conn: sqlite3.Connection,
    mode: str,
    target_approver_a: int,
    target_approver_b: Optional[int] = None,
    skill_id: Optional[str] = None,
    since_ts: Optional[str] = None,
    until_ts: Optional[str] = None,
) -> Tuple[List[sqlite3.Row], Optional[str], Optional[str]]:
    if mode not in ("single", "pair"):
        raise ValidationError("Rollback mode must be 'single' or 'pair'.")

    try:
        app_a = int(target_approver_a)
    except (TypeError, ValueError) as exc:
        raise ValidationError("target_approver_a is required.") from exc
    get_user_by_id(conn, app_a)

    app_b: Optional[int] = None
    if mode == "pair":
        if target_approver_b is None:
            raise ValidationError("target_approver_b is required for pair mode.")
        try:
            app_b = int(target_approver_b)
        except (TypeError, ValueError) as exc:
            raise ValidationError("Invalid target_approver_b.") from exc
        if app_b == app_a:
            raise ValidationError("target_approver_a and target_approver_b must be distinct users.")
        get_user_by_id(conn, app_b)

    since_dt = _parse_iso_dt(since_ts, "since_ts")
    until_dt = _parse_iso_dt(until_ts, "until_ts")
    clean_skill = skill_id.strip() if isinstance(skill_id, str) and skill_id.strip() else None

    with DB_LOCK:
        if mode == "single":
            rows = conn.execute(
                """
                SELECT e.*, lu.display_name AS learner_name, au.display_name AS approver_name
                FROM endorsements e
                JOIN users lu ON lu.id = e.learner_id
                LEFT JOIN users au ON au.id = e.approver_id
                WHERE e.revoked_by_batch_id IS NULL AND e.approver_id = ?
                ORDER BY e.created_at ASC, e.id ASC
                """,
                (app_a,),
            ).fetchall()
        else:
            rows = conn.execute(
                """
                SELECT e.*, lu.display_name AS learner_name, au.display_name AS approver_name
                FROM endorsements e
                JOIN users lu ON lu.id = e.learner_id
                LEFT JOIN users au ON au.id = e.approver_id
                WHERE e.revoked_by_batch_id IS NULL AND e.approver_id IN (?, ?)
                ORDER BY e.created_at ASC, e.id ASC
                """,
                (app_a, app_b),
            ).fetchall()

    filtered: List[sqlite3.Row] = []
    for r in rows:
        if clean_skill and r["skill_id"] != clean_skill:
            continue
        created_dt = _parse_iso_dt(r["created_at"], "created_at")
        if since_dt and created_dt and created_dt < since_dt:
            continue
        if until_dt and created_dt and created_dt > until_dt:
            continue
        filtered.append(r)

    if mode == "single":
        return (
            filtered,
            since_dt.strftime("%Y-%m-%dT%H:%M:%SZ") if since_dt else None,
            until_dt.strftime("%Y-%m-%dT%H:%M:%SZ") if until_dt else None,
        )

    approvers_by_pair: Dict[Tuple[int, str], Set[int]] = defaultdict(set)
    for r in filtered:
        if r["approver_id"] is not None:
            approvers_by_pair[(r["learner_id"], r["skill_id"])].add(r["approver_id"])

    colluding_pairs = {
        pair for pair, approvers in approvers_by_pair.items() if app_a in approvers and app_b in approvers
    }
    selected = [r for r in filtered if (r["learner_id"], r["skill_id"]) in colluding_pairs]
    return (
        selected,
        since_dt.strftime("%Y-%m-%dT%H:%M:%SZ") if since_dt else None,
        until_dt.strftime("%Y-%m-%dT%H:%M:%SZ") if until_dt else None,
    )


def _fallback_evaluate(catalog: Optional[Dict[str, Any]], achieved: Dict[str, float]) -> Dict[str, Any]:
    if catalog is not None:
        return _evaluate_graph(catalog, achieved)
    skills_out = {}
    for sid, lvl in achieved.items():
        skills_out[sid] = {
            "status": "unlocked" if lvl > 0 else "locked",
            "achieved_level": lvl,
            "effective_level": lvl,
        }
    return {"skills": skills_out, "domains": {}}


def preview_rollback(
    conn: sqlite3.Connection,
    mode: str,
    target_approver_a: int,
    target_approver_b: Optional[int] = None,
    skill_id: Optional[str] = None,
    since_ts: Optional[str] = None,
    until_ts: Optional[str] = None,
    catalog: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    targets, _, _ = _select_rollback_endorsements(
        conn, mode, target_approver_a, target_approver_b, skill_id, since_ts, until_ts
    )
    target_ids = {r["id"] for r in targets}
    affected_learners_ids = sorted({r["learner_id"] for r in targets})

    skills_meta = catalog.get("skills", {}) if catalog else {}
    affected_learners: List[Dict[str, Any]] = []
    total_skill_drops = 0
    total_newly_suspended = 0

    for lid in affected_learners_ids:
        learner = get_user_by_id(conn, lid)
        all_active = _fetch_active_endorsements_for_learner(conn, lid)

        by_skill_before: Dict[str, List[sqlite3.Row]] = defaultdict(list)
        by_skill_after: Dict[str, List[sqlite3.Row]] = defaultdict(list)
        for r in all_active:
            by_skill_before[r["skill_id"]].append(r)
            if r["id"] not in target_ids:
                by_skill_after[r["skill_id"]].append(r)

        before_achieved = {
            sid: compute_skill_standing(rows)["achieved_level"]
            for sid, rows in by_skill_before.items()
        }
        after_achieved = {
            sid: compute_skill_standing(rows)["achieved_level"]
            for sid, rows in by_skill_after.items()
        }
        before_achieved = {k: v for k, v in before_achieved.items() if v > 0.0}
        after_achieved = {k: v for k, v in after_achieved.items() if v > 0.0}

        before_eval = _fallback_evaluate(catalog, before_achieved)
        after_eval = _fallback_evaluate(catalog, after_achieved)

        all_sids = set(skills_meta.keys()) | set(before_achieved.keys()) | set(after_achieved.keys())

        skill_drops: List[Dict[str, Any]] = []
        newly_suspended: List[Dict[str, Any]] = []
        for sid in sorted(all_sids):
            b_s = before_eval["skills"].get(sid, {})
            a_s = after_eval["skills"].get(sid, {})
            b_ach = before_achieved.get(sid, 0.0)
            a_ach = after_achieved.get(sid, 0.0)
            b_eff = float(b_s.get("effective_level", b_ach))
            a_eff = float(a_s.get("effective_level", a_ach))
            b_stat = b_s.get("status", "unlocked" if b_ach > 0 else "locked")
            a_stat = a_s.get("status", "unlocked" if a_ach > 0 else "locked")
            s_name = skills_meta.get(sid, {}).get("name", sid)

            if b_ach != a_ach or b_eff != a_eff:
                skill_drops.append(
                    {
                        "skill_id": sid,
                        "skill_name": s_name,
                        "before_achieved": b_ach,
                        "after_achieved": a_ach,
                        "before_effective": b_eff,
                        "after_effective": a_eff,
                        "before_status": b_stat,
                        "after_status": a_stat,
                    }
                )
            if a_stat == "locked_suspended" and b_stat != "locked_suspended":
                newly_suspended.append(
                    {
                        "skill_id": sid,
                        "skill_name": s_name,
                        "achieved_level": a_ach,
                        "before_status": b_stat,
                        "after_status": a_stat,
                    }
                )

        total_skill_drops += len(skill_drops)
        total_newly_suspended += len(newly_suspended)
        affected_learners.append(
            {
                "learner_id": lid,
                "learner_name": learner["display_name"],
                "skill_drops": skill_drops,
                "newly_suspended_skills": newly_suspended,
            }
        )

    return {
        "mode": mode,
        "affected_endorsement_count": len(target_ids),
        "affected_endorsement_ids": sorted(target_ids),
        "affected_learner_count": len(affected_learners),
        "total_skill_drops": total_skill_drops,
        "total_newly_suspended": total_newly_suspended,
        "affected_learners": affected_learners,
    }


def _display_or_former(name_val: Optional[str], id_val: Optional[int]) -> Optional[str]:
    if name_val is not None:
        return name_val
    return "Former member" if id_val is not None else None


def _serialize_batch(row: sqlite3.Row) -> Dict[str, Any]:
    keys = set(row.keys())
    return {
        "id": row["id"],
        "mode": row["mode"],
        "target_approver_a": row["target_approver_a"],
        "target_approver_a_name": (
            _display_or_former(row["target_approver_a_name"], row["target_approver_a"])
            if "target_approver_a_name" in keys
            else None
        ),
        "target_approver_b": row["target_approver_b"],
        "target_approver_b_name": (
            _display_or_former(row["target_approver_b_name"], row["target_approver_b"])
            if "target_approver_b_name" in keys
            else None
        ),
        "skill_id": row["skill_id"],
        "since_ts": row["since_ts"],
        "until_ts": row["until_ts"],
        "reason": row["reason"],
        "created_by_admin_id": row["created_by_admin_id"],
        "created_by_admin_name": (
            _display_or_former(row["created_by_admin_name"], row["created_by_admin_id"])
            if "created_by_admin_name" in keys
            else None
        ),
        "created_at": row["created_at"],
        "undone_at": row["undone_at"],
        "undone_by_admin_id": row["undone_by_admin_id"],
        "undone_by_admin_name": (
            _display_or_former(row["undone_by_admin_name"], row["undone_by_admin_id"])
            if "undone_by_admin_name" in keys
            else None
        ),
        "affected_count": row["affected_count"] if "affected_count" in keys else 0,
    }


def commit_rollback(
    conn: sqlite3.Connection,
    admin_id: int,
    mode: str = "",
    target_approver_a: Optional[int] = None,
    target_approver_b: Optional[int] = None,
    skill_id: Optional[str] = None,
    since_ts: Optional[str] = None,
    until_ts: Optional[str] = None,
    reason: str = "",
    endorsement_ids: Optional[List[int]] = None,
) -> Dict[str, Any]:
    clean_reason = str(reason or "").strip()[:200]
    clean_skill = skill_id.strip() if isinstance(skill_id, str) and skill_id.strip() else None

    with DB_LOCK:
        if endorsement_ids is not None:
            if not isinstance(endorsement_ids, list) or len(endorsement_ids) == 0:
                raise ValidationError("Select at least one active sign-off to roll back.")
            clean_ids: List[int] = []
            seen_ids: Set[int] = set()
            for raw_id in endorsement_ids:
                try:
                    eid = int(raw_id)
                except (TypeError, ValueError) as exc:
                    raise ValidationError(f"Invalid endorsement id: {raw_id!r}") from exc
                if eid > 0 and eid not in seen_ids:
                    seen_ids.add(eid)
                    clean_ids.append(eid)
            if not clean_ids:
                raise ValidationError("Select at least one active sign-off to roll back.")

            found_rows: List[sqlite3.Row] = []
            for start in range(0, len(clean_ids), 500):
                chunk = clean_ids[start : start + 500]
                placeholders = ",".join("?" for _ in chunk)
                found_rows.extend(
                    conn.execute(
                        f"""
                        SELECT id, approver_id, skill_id
                        FROM endorsements
                        WHERE id IN ({placeholders}) AND revoked_by_batch_id IS NULL
                        """,
                        tuple(chunk),
                    ).fetchall()
                )
            if not found_rows:
                raise ValidationError("No active endorsements match the selected sign-offs.")

            target_ids = [r["id"] for r in found_rows]
            unique_approvers = sorted(
                {int(r["approver_id"]) for r in found_rows if r["approver_id"] is not None}
            )
            if target_approver_a is not None and str(target_approver_a).strip() != "":
                try:
                    app_a: Optional[int] = int(target_approver_a)
                except (TypeError, ValueError) as exc:
                    raise ValidationError("Invalid target_approver_a.") from exc
                get_user_by_id(conn, app_a)
            else:
                app_a = unique_approvers[0] if unique_approvers else None

            if target_approver_b is not None and str(target_approver_b).strip() != "":
                try:
                    parsed_b = int(target_approver_b)
                except (TypeError, ValueError) as exc:
                    raise ValidationError("Invalid target_approver_b.") from exc
                if parsed_b != app_a:
                    get_user_by_id(conn, parsed_b)
                    app_b: Optional[int] = parsed_b
                else:
                    app_b = None
            elif len(unique_approvers) > 1:
                app_b = next((a for a in unique_approvers if a != app_a), None)
            else:
                app_b = None
            eff_mode = "pair" if app_b is not None else "single"
            since_dt = _parse_iso_dt(since_ts, "since_ts")
            until_dt = _parse_iso_dt(until_ts, "until_ts")
            norm_since = since_dt.strftime("%Y-%m-%dT%H:%M:%SZ") if since_dt else None
            norm_until = until_dt.strftime("%Y-%m-%dT%H:%M:%SZ") if until_dt else None
        else:
            targets, norm_since, norm_until = _select_rollback_endorsements(
                conn, mode, target_approver_a, target_approver_b, clean_skill, since_ts, until_ts
            )
            if not targets:
                raise ValidationError("No active endorsements match the rollback criteria.")
            target_ids = [r["id"] for r in targets]
            eff_mode = mode
            app_a = int(target_approver_a)
            app_b = int(target_approver_b) if mode == "pair" and target_approver_b is not None else None

        now = utc_now_iso()

        with conn:
            cur = conn.execute(
                """
                INSERT INTO revocation_batches
                  (mode, target_approver_a, target_approver_b, skill_id, since_ts, until_ts,
                   reason, created_by_admin_id, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (eff_mode, app_a, app_b, clean_skill, norm_since, norm_until, clean_reason, admin_id, now),
            )
            batch_id = int(cur.lastrowid)
            revoked_count = 0
            for start in range(0, len(target_ids), 500):
                chunk = target_ids[start : start + 500]
                placeholders = ",".join("?" for _ in chunk)
                upd = conn.execute(
                    f"""
                    UPDATE endorsements
                    SET revoked_by_batch_id = ?
                    WHERE id IN ({placeholders}) AND revoked_by_batch_id IS NULL
                    """,
                    (batch_id, *chunk),
                )
                revoked_count += max(0, upd.rowcount)
            record_security_event(
                conn,
                "rollback_committed",
                actor_id=admin_id,
                meta={"batch_id": batch_id, "mode": eff_mode, "revoked_count": revoked_count},
            )

        batch_row = _fetch_batch_row(conn, batch_id)

    perf_cache.bump_endorsements(conn)
    return {"batch": _serialize_batch(batch_row), "revoked_count": revoked_count}


def _fetch_batch_row(conn: sqlite3.Connection, batch_id: int) -> Optional[sqlite3.Row]:
    return conn.execute(
        """
        SELECT b.*,
               ua.display_name AS target_approver_a_name,
               ub.display_name AS target_approver_b_name,
               ca.display_name AS created_by_admin_name,
               ua2.display_name AS undone_by_admin_name,
               (SELECT COUNT(*) FROM endorsements e WHERE e.revoked_by_batch_id = b.id) AS affected_count
        FROM revocation_batches b
        LEFT JOIN users ua ON ua.id = b.target_approver_a
        LEFT JOIN users ub ON ub.id = b.target_approver_b
        LEFT JOIN users ca ON ca.id = b.created_by_admin_id
        LEFT JOIN users ua2 ON ua2.id = b.undone_by_admin_id
        WHERE b.id = ?
        """,
        (batch_id,),
    ).fetchone()


def undo_rollback(conn: sqlite3.Connection, batch_id: int, admin_id: int) -> Dict[str, Any]:
    now = utc_now_iso()
    with DB_LOCK:
        row = _fetch_batch_row(conn, batch_id)
        if row is None:
            raise NotFoundError("Rollback batch not found.")
        if row["undone_at"] is not None:
            raise ConflictError("Rollback batch has already been undone.")
        with conn:
            cur = conn.execute(
                "UPDATE endorsements SET revoked_by_batch_id = NULL WHERE revoked_by_batch_id = ?",
                (batch_id,),
            )
            restored_count = cur.rowcount
            conn.execute(
                """
                UPDATE revocation_batches
                SET undone_at = ?, undone_by_admin_id = ?
                WHERE id = ?
                """,
                (now, admin_id, batch_id),
            )
            record_security_event(
                conn,
                "rollback_undone",
                actor_id=admin_id,
                meta={"batch_id": batch_id, "restored_count": restored_count},
            )
        updated = _fetch_batch_row(conn, batch_id)
    perf_cache.bump_endorsements(conn)
    return {"batch": _serialize_batch(updated), "restored_count": restored_count}


def get_audit_log(
    conn: sqlite3.Connection,
    approver_id: Optional[int] = None,
    learner_id: Optional[int] = None,
    skill_id: Optional[str] = None,
    include_revoked: bool = True,
) -> Dict[str, Any]:
    clauses: List[str] = []
    params: List[Any] = []
    if approver_id is not None:
        clauses.append("e.approver_id = ?")
        params.append(int(approver_id))
    if learner_id is not None:
        clauses.append("e.learner_id = ?")
        params.append(int(learner_id))
    if skill_id:
        clauses.append("e.skill_id = ?")
        params.append(skill_id.strip())
    if not include_revoked:
        clauses.append("e.revoked_by_batch_id IS NULL")

    where_sql = f"WHERE {' AND '.join(clauses)}" if clauses else ""

    with DB_LOCK:
        e_rows = conn.execute(
            f"""
            SELECT e.*,
                   lu.display_name AS learner_name,
                   au.display_name AS approver_name
            FROM endorsements e
            JOIN users lu ON lu.id = e.learner_id
            LEFT JOIN users au ON au.id = e.approver_id
            {where_sql}
            ORDER BY e.created_at DESC, e.id DESC
            """,
            tuple(params),
        ).fetchall()

        b_rows = conn.execute(
            """
            SELECT b.*,
                   ua.display_name AS target_approver_a_name,
                   ub.display_name AS target_approver_b_name,
                   ca.display_name AS created_by_admin_name,
                   ua2.display_name AS undone_by_admin_name,
                   (SELECT COUNT(*) FROM endorsements e WHERE e.revoked_by_batch_id = b.id) AS affected_count
            FROM revocation_batches b
            LEFT JOIN users ua ON ua.id = b.target_approver_a
            LEFT JOIN users ub ON ub.id = b.target_approver_b
            LEFT JOIN users ca ON ca.id = b.created_by_admin_id
            LEFT JOIN users ua2 ON ua2.id = b.undone_by_admin_id
            ORDER BY b.id DESC
            """
        ).fetchall()

    endorsements_out = [
        {
            "id": r["id"],
            "learner_id": r["learner_id"],
            "learner_name": r["learner_name"],
            "skill_id": r["skill_id"],
            "level": x2_to_level(r["level_x2"]),
            "approver_id": r["approver_id"],
            "approver_name": r["approver_name"] or "Former member",
            "approver_authority": r["approver_authority"],
            "created_at": r["created_at"],
            "revoked_by_batch_id": r["revoked_by_batch_id"],
        }
        for r in e_rows
    ]
    batches_out = [_serialize_batch(b) for b in b_rows]

    return {"endorsements": endorsements_out, "revocation_batches": batches_out}
