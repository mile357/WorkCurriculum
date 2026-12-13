"""Marzano 0.0-4.0 scale conversion, per-skill standings, focus skills, and tree visibility.

Standings are always derived live from the append-only `endorsements` ledger:
one active Org Admin ('guide') or Line Manager ('line') endorsement suffices at any
level (0.5-4.0), while Level-4 Peer Mentors ('peer') need a 2-distinct-peer quorum
and are capped at 3.0. Anonymized endorsements (`approver_id IS NULL` after a former
member is purged) remain distinct via `-id` so earned mastery and quorum never break.
"""

from __future__ import annotations

import math
import sqlite3
from collections import defaultdict
from typing import Any, Dict, Iterable, List, Mapping, Optional, Set, Tuple

from lc_engine.db import DB_LOCK, DB_OPERATIONAL_ERRORS, utc_now_iso
from lc_engine.errors import NotFoundError, ValidationError
from lc_engine.org import get_user_by_id


def _evaluate_graph(
    catalog: Dict[str, Any],
    achieved_levels: Dict[str, float],
    *,
    read_only: bool = False,
) -> Dict[str, Any]:
    from lc_engine.perf_cache import eval_graph_cached

    return eval_graph_cached(catalog, achieved_levels, read_only=read_only)


def level_to_x2(level: Any, allow_zero: bool = False) -> int:
    """Convert a Marzano 0.0-4.0 half-step float into integer level_x2."""
    if isinstance(level, bool) or level is None:
        raise ValidationError("Level must be a number between 0.5 and 4.0.")
    try:
        val = float(level)
    except (TypeError, ValueError) as exc:
        raise ValidationError("Level must be a valid number.") from exc
    if not math.isfinite(val):
        raise ValidationError("Level must be finite.")
    x2_float = val * 2.0
    if abs(x2_float - round(x2_float)) > 1e-9:
        raise ValidationError("Level must be a multiple of 0.5.")
    x2 = int(round(x2_float))
    min_x2 = 0 if allow_zero else 1
    if x2 < min_x2 or x2 > 8:
        low_str = "0.0" if allow_zero else "0.5"
        raise ValidationError(f"Level must be between {low_str} and 4.0.")
    return x2


def x2_to_level(level_x2: int) -> float:
    return round(int(level_x2) / 2.0, 1)


def _peer_distinct_key(row: Mapping[str, Any]) -> Any:
    aid = row["approver_id"]
    if aid is not None:
        return int(aid)
    try:
        keys = row.keys()  # type: ignore[attr-defined]
        ptok = row["purged_approver_token"] if "purged_approver_token" in keys else None
    except Exception:
        ptok = None
    if ptok:
        return str(ptok)
    return -int(row["id"])


def _first_threshold_reached_at(
    rows: List[Mapping[str, Any]], target_x2: int
) -> Optional[str]:
    """Return earliest created_at timestamp when chronological endorsements reached target_x2."""
    if not rows:
        return None
    chronological = sorted(rows, key=lambda r: (str(r["created_at"] or ""), int(r["id"] or 0)))
    peer_approvers: Set[int] = set()
    for r in chronological:
        if int(r["level_x2"]) < target_x2:
            continue
        if r["approver_authority"] in ("guide", "line"):
            return str(r["created_at"] or "") or None
        if target_x2 <= 6:
            peer_approvers.add(_peer_distinct_key(r))
            if len(peer_approvers) >= 2:
                return str(r["created_at"] or "") or None
    return None


def compute_skill_standing(endorsement_rows: Iterable[Mapping[str, Any]]) -> Dict[str, Any]:
    """Compute achieved level, pending 1/2 peer status, earned timestamps, and history for one skill."""
    rows = list(endorsement_rows)
    achieved_x2 = 0
    for lvl in range(8, 0, -1):
        has_single = any(
            r["approver_authority"] in ("guide", "line") and r["level_x2"] >= lvl for r in rows
        )
        peer_approvers = {
            _peer_distinct_key(r)
            for r in rows
            if r["approver_authority"] == "peer" and r["level_x2"] >= lvl
        }
        if has_single or (lvl <= 6 and len(peer_approvers) >= 2):
            achieved_x2 = lvl
            break

    earned_3_at = _first_threshold_reached_at(rows, 6) if achieved_x2 >= 6 else None
    earned_4_at = _first_threshold_reached_at(rows, 8) if achieved_x2 >= 8 else None

    pending_peer: Optional[Dict[str, Any]] = None
    for lvl in range(6, achieved_x2, -1):
        matching_peers: Dict[int, Mapping[str, Any]] = {}
        for r in rows:
            if r["approver_authority"] == "peer" and r["level_x2"] >= lvl:
                pkey = _peer_distinct_key(r)
                prev = matching_peers.get(pkey)
                if prev is None or (r["created_at"], r["id"]) > (prev["created_at"], prev["id"]):
                    matching_peers[pkey] = r
        if len(matching_peers) == 1:
            approver_row = next(iter(matching_peers.values()))
            pending_peer = {
                "target_level": x2_to_level(lvl),
                "count": 1,
                "required": 2,
                "approvers": [
                    {
                        "id": approver_row["approver_id"],
                        "name": approver_row["approver_name"] or "Former member",
                        "created_at": approver_row["created_at"],
                    }
                ],
            }
            break

    ordered_rows = sorted(rows, key=lambda r: (r["created_at"], r["id"]), reverse=True)

    def _row_skill_hash(row: Mapping[str, Any]) -> Optional[str]:
        try:
            keys = row.keys()  # type: ignore[attr-defined]
            return row["skill_hash"] if "skill_hash" in keys else None
        except Exception:
            return None

    formatted = [
        {
            "id": r["id"],
            "level": x2_to_level(r["level_x2"]),
            "approver_id": r["approver_id"],
            "approver_name": r["approver_name"] or "Former member",
            "approver_authority": r["approver_authority"],
            "created_at": r["created_at"],
            "skill_hash": _row_skill_hash(r),
        }
        for r in ordered_rows
    ]

    return {
        "achieved_x2": achieved_x2,
        "achieved_level": x2_to_level(achieved_x2),
        "earned_3_at": earned_3_at,
        "earned_4_at": earned_4_at,
        "pending_peer_endorsement": pending_peer,
        "endorsements": formatted,
    }


def _fetch_active_endorsements_for_learner(
    conn: sqlite3.Connection, learner_id: int
) -> List[sqlite3.Row]:
    with DB_LOCK:
        return conn.execute(
            """
            SELECT e.*, u.display_name AS approver_name
            FROM endorsements e
            LEFT JOIN users u ON u.id = e.approver_id
            WHERE e.learner_id = ? AND e.revoked_by_batch_id IS NULL
            ORDER BY e.created_at ASC, e.id ASC
            """,
            (learner_id,),
        ).fetchall()


def get_learner_standings(conn: sqlite3.Connection, learner_id: int) -> Dict[str, Dict[str, Any]]:
    rows = _fetch_active_endorsements_for_learner(conn, learner_id)
    grouped: Dict[str, List[sqlite3.Row]] = defaultdict(list)
    for row in rows:
        grouped[row["skill_id"]].append(row)
    return {skill_id: compute_skill_standing(skill_rows) for skill_id, skill_rows in grouped.items()}


def get_learner_achieved_levels(conn: sqlite3.Connection, learner_id: int) -> Dict[str, float]:
    return get_learners_achieved_levels_batch(conn, [int(learner_id)]).get(int(learner_id), {})


def get_learners_achieved_levels_batch(
    conn: sqlite3.Connection, learner_ids: Iterable[int]
) -> Dict[int, Dict[str, float]]:
    """Compute achieved levels (>= 0.5) for many learners in a single SQLite query.

    Uses the exact same Marzano quorum semantics as `compute_skill_standing`:
    a single 'guide'/'line' endorsement achieves its level up to 4.0, while 'peer'
    endorsements require 2 distinct approvers (`approver_id` or `-id` when anonymized)
    and are capped at 3.0 (`level_x2 <= 6`).
    """
    unique_ids = sorted({int(uid) for uid in learner_ids})
    if not unique_ids:
        return {}

    # Track per (learner_id, skill_id): max single-authority x2 and peer endorsements
    single_max: Dict[int, Dict[str, int]] = defaultdict(dict)
    peer_by_skill: Dict[int, Dict[str, List[Tuple[int, Any]]]] = defaultdict(
        lambda: defaultdict(list)
    )

    with DB_LOCK:
        for start in range(0, len(unique_ids), 500):
            chunk = unique_ids[start : start + 500]
            placeholders = ",".join("?" for _ in chunk)
            rows = conn.execute(
                f"""
                SELECT id, learner_id, skill_id, level_x2, approver_id, approver_authority, purged_approver_token
                FROM endorsements
                WHERE learner_id IN ({placeholders}) AND revoked_by_batch_id IS NULL
                """,
                tuple(chunk),
            ).fetchall()
            for r in rows:
                lid = int(r[1])
                sid = str(r[2])
                lvl_x2 = int(r[3])
                auth = r[5]
                if auth in ("guide", "line"):
                    cur = single_max[lid].get(sid, 0)
                    if lvl_x2 > cur:
                        single_max[lid][sid] = lvl_x2
                elif auth == "peer":
                    aid = r[4]
                    ptok = r[6]
                    pkey: Any = int(aid) if aid is not None else (str(ptok) if ptok else -int(r[0]))
                    peer_by_skill[lid][sid].append((lvl_x2, pkey))

    result: Dict[int, Dict[str, float]] = {uid: {} for uid in unique_ids}
    for uid in unique_ids:
        s_map = single_max.get(uid, {})
        p_map = peer_by_skill.get(uid, {})
        all_skills = set(s_map.keys()) | set(p_map.keys())
        out_u: Dict[str, float] = {}
        for sid in all_skills:
            best_x2 = s_map.get(sid, 0)
            peers = p_map.get(sid)
            if peers and best_x2 < 6:
                # Find highest level_x2 <= 6 with >= 2 distinct peers
                max_by_peer: Dict[int, int] = {}
                for lvl_x2, pkey in peers:
                    capped = 6 if lvl_x2 > 6 else lvl_x2
                    if capped > max_by_peer.get(pkey, 0):
                        max_by_peer[pkey] = capped
                if len(max_by_peer) >= 2:
                    # Second highest distinct peer level is the exact 2-peer quorum level!
                    peer_levels = sorted(max_by_peer.values(), reverse=True)
                    if peer_levels[1] > best_x2:
                        best_x2 = peer_levels[1]
            if best_x2 > 0:
                out_u[sid] = x2_to_level(best_x2)
        result[uid] = out_u
    return result


def _skill_is_unlocked_l4(eval_res: Dict[str, Any], skill_id: str) -> bool:
    skills_map = eval_res.get("skills", {})
    s_eval = skills_map.get(skill_id)
    if not s_eval:
        return False
    status = s_eval.get("status")
    unlocked_set = eval_res.get("unlocked_skills")
    is_unlocked = (skill_id in unlocked_set) if unlocked_set is not None else (
        status not in ("locked", "locked_suspended")
    )
    return bool(is_unlocked and float(s_eval.get("effective_level", 0.0)) >= 4.0)


def get_user_tree_preferences(conn: sqlite3.Connection, user_id: int) -> Dict[str, bool]:
    """Return explicit per-tree visibility overrides {tree_id: bool} for a user."""
    try:
        with DB_LOCK:
            rows = conn.execute(
                "SELECT tree_id, visible FROM user_tree_preferences WHERE user_id = ?",
                (user_id,),
            ).fetchall()
    except DB_OPERATIONAL_ERRORS:
        return {}
    return {str(r["tree_id"]): bool(r["visible"]) for r in rows}


def _find_owner_tree_id(catalog: Mapping[str, Any], domain_id: str) -> Optional[str]:
    for tree in catalog.get("trees") or []:
        if domain_id in (tree.get("domain_ids") or []):
            return str(tree.get("id") or "") or None
    return None


def resolve_user_visible_tree_ids(
    catalog: Mapping[str, Any],
    user_prefs: Mapping[str, bool],
    achieved_levels: Mapping[str, float],
    active_skill_ids: Iterable[str],
) -> List[str]:
    """Resolve ordered visible tree_ids for a learner without hiding existing progress."""
    raw_trees = list(catalog.get("trees") or [])
    if not raw_trees:
        return []

    tree_ids = [str(t.get("id") or "") for t in raw_trees if t.get("id")]
    if not tree_ids:
        return []

    primary_tid = "life-curriculum" if "life-curriculum" in tree_ids else tree_ids[0]
    domain_to_tree: Dict[str, str] = {}
    for t in raw_trees:
        tid = str(t.get("id") or "")
        for did in t.get("domain_ids") or []:
            domain_to_tree[str(did)] = tid

    active_set = set(active_skill_ids or ())
    trees_with_activity: Set[str] = set()
    skills_map = catalog.get("skills") or {}
    for sid, s_def in skills_map.items():
        if sid in active_set or float(achieved_levels.get(sid, 0.0) or 0.0) > 0.0:
            owner_tid = domain_to_tree.get(str(s_def.get("domain_id") or ""))
            if owner_tid:
                trees_with_activity.add(owner_tid)

    visible_ids: List[str] = []
    for tid in tree_ids:
        if tid in user_prefs:
            if user_prefs[tid]:
                visible_ids.append(tid)
        elif tid == primary_tid or tid in trees_with_activity:
            visible_ids.append(tid)

    if not visible_ids:
        visible_ids = [primary_tid]
    return visible_ids


def set_user_tree_visibility(
    conn: sqlite3.Connection,
    user_id: int,
    tree_id: str,
    visible: bool,
    catalog: Mapping[str, Any],
) -> Dict[str, Any]:
    """Show or hide an installed skill tree for a learner (non-destructive; preserves all endorsements/badges)."""
    if not isinstance(tree_id, str) or not tree_id.strip():
        raise ValidationError("tree_id is required.")
    if not isinstance(visible, bool):
        raise ValidationError("visible must be a boolean.")
    clean_tid = tree_id.strip()

    target_tree: Optional[Dict[str, Any]] = None
    for t in catalog.get("trees") or []:
        if str(t.get("id") or "") == clean_tid:
            target_tree = t
            break
    if target_tree is None:
        raise NotFoundError(f"Skill tree '{clean_tid}' not found.")

    get_user_by_id(conn, user_id)
    standings = get_learner_standings(conn, user_id)
    achieved_levels = {
        sid: data["achieved_level"]
        for sid, data in standings.items()
        if data["achieved_level"] > 0.0
    }
    now = utc_now_iso()
    unpinned_count = 0

    with DB_LOCK:
        prefs = get_user_tree_preferences(conn, user_id)
        active_ids = get_active_skill_ids(conn, user_id)
        current_visible = resolve_user_visible_tree_ids(
            catalog, prefs, achieved_levels, active_ids
        )
        if not visible:
            remaining = [tid for tid in current_visible if tid != clean_tid]
            if not remaining:
                raise ValidationError("Keep at least one skill tree visible.")

        tree_domain_set = set(str(d) for d in (target_tree.get("domain_ids") or []))
        tree_skill_ids = [
            sid
            for sid, sk in (catalog.get("skills") or {}).items()
            if str(sk.get("domain_id") or "") in tree_domain_set
        ]

        with conn:
            conn.execute(
                """
                INSERT INTO user_tree_preferences (user_id, tree_id, visible, updated_at)
                VALUES (?, ?, ?, ?)
                ON CONFLICT(user_id, tree_id) DO UPDATE SET
                  visible = excluded.visible,
                  updated_at = excluded.updated_at
                """,
                (user_id, clean_tid, 1 if visible else 0, now),
            )
            if not visible and tree_skill_ids:
                placeholders = ",".join("?" for _ in tree_skill_ids)
                cur = conn.execute(
                    f"DELETE FROM active_skills WHERE user_id = ? AND skill_id IN ({placeholders})",
                    (user_id, *tree_skill_ids),
                )
                unpinned_count = int(cur.rowcount or 0)

        updated_prefs = get_user_tree_preferences(conn, user_id)
        updated_active = get_active_skill_ids(conn, user_id)
        updated_visible = resolve_user_visible_tree_ids(
            catalog, updated_prefs, achieved_levels, updated_active
        )

    return {
        "tree_id": clean_tid,
        "visible": visible,
        "visible_tree_ids": updated_visible,
        "active_skill_ids": updated_active,
        "unpinned_count": unpinned_count,
    }


def get_active_skill_ids(conn: sqlite3.Connection, user_id: int) -> List[str]:
    with DB_LOCK:
        rows = conn.execute(
            "SELECT skill_id FROM active_skills WHERE user_id = ? ORDER BY pinned_at ASC, skill_id ASC",
            (user_id,),
        ).fetchall()
    return [r["skill_id"] for r in rows]


def toggle_active_skill(
    conn: sqlite3.Connection,
    user_id: int,
    skill_id: str,
    catalog: Optional[Dict[str, Any]] = None,
) -> Tuple[List[str], bool]:
    if not isinstance(skill_id, str) or not skill_id.strip():
        raise ValidationError("skill_id is required.")
    sid = skill_id.strip()
    if catalog is not None and sid not in catalog.get("skills", {}):
        raise NotFoundError(f"Skill '{sid}' not found.")

    now = utc_now_iso()
    with DB_LOCK:
        existing = conn.execute(
            "SELECT 1 FROM active_skills WHERE user_id = ? AND skill_id = ?",
            (user_id, sid),
        ).fetchone()
        with conn:
            if existing is not None:
                conn.execute(
                    "DELETE FROM active_skills WHERE user_id = ? AND skill_id = ?",
                    (user_id, sid),
                )
                is_active = False
            else:
                conn.execute(
                    "INSERT INTO active_skills (user_id, skill_id, pinned_at) VALUES (?, ?, ?)",
                    (user_id, sid, now),
                )
                is_active = True
                if catalog is not None:
                    s_def = catalog.get("skills", {}).get(sid) or {}
                    owner_tid = _find_owner_tree_id(catalog, str(s_def.get("domain_id") or ""))
                    if owner_tid:
                        conn.execute(
                            """
                            INSERT INTO user_tree_preferences (user_id, tree_id, visible, updated_at)
                            VALUES (?, ?, 1, ?)
                            ON CONFLICT(user_id, tree_id) DO UPDATE SET
                              visible = 1,
                              updated_at = excluded.updated_at
                            """,
                            (user_id, owner_tid, now),
                        )
        updated = get_active_skill_ids(conn, user_id)
    return updated, is_active
