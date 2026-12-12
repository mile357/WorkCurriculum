"""Capability celebrations: Home + Map watermarks for real capability events only.

Tracks newly earned Skill Badges (3.0 solid / 4.0 gold), Domain Completion Badges,
first Peer Mentor (4.0) unlock, 2.0 Foundations previews, and newly unlocked map
nodes/domains. There is deliberately no XP, Character Level, Rank, or replay state.

Legacy watermark keys from the retired gamification layer (`home_seen_level`,
`home_seen_rank_title`, `last_celebration`) are tolerated on read, ignored, and
dropped on the next write (and stripped by Migration v2).
"""

from __future__ import annotations

import json
import sqlite3
from typing import Any, Dict, List, Mapping, Optional, Tuple

from lc_engine.auth import ValidationError
from lc_engine.db import DB_LOCK
from lc_engine.ledger.standings import _evaluate_graph

LEGACY_CELEBRATION_KEYS = ("home_seen_level", "home_seen_rank_title", "last_celebration")


def _badge_key(badge: Mapping[str, Any]) -> str:
    return f"{badge.get('kind', 'skill')}:{badge.get('id', '')}:{badge.get('tier', 'solid')}"


def _strip_legacy_keys(data: Dict[str, Any]) -> Dict[str, Any]:
    return {k: v for k, v in data.items() if k not in LEGACY_CELEBRATION_KEYS}


def _load_user_celebrations(conn: sqlite3.Connection, user_id: int) -> Optional[Dict[str, Any]]:
    with DB_LOCK:
        row = conn.execute(
            "SELECT celebrations_json FROM users WHERE id = ?", (user_id,)
        ).fetchone()
    if row is None or not row["celebrations_json"]:
        return None
    try:
        parsed = json.loads(row["celebrations_json"])
    except Exception:
        return None
    return _strip_legacy_keys(parsed) if isinstance(parsed, dict) else None


def _save_user_celebrations(
    conn: sqlite3.Connection, user_id: int, data: Dict[str, Any]
) -> None:
    encoded = json.dumps(_strip_legacy_keys(data), separators=(",", ":"))
    with DB_LOCK:
        with conn:
            conn.execute(
                "UPDATE users SET celebrations_json = ? WHERE id = ?",
                (encoded, user_id),
            )


def _zero_progress_unlocks(catalog: Dict[str, Any]) -> Tuple[List[str], List[str]]:
    base_eval = _evaluate_graph(catalog, {}, read_only=True)
    base_domains = sorted(
        did for did, d_eval in base_eval.get("domains", {}).items() if d_eval.get("unlocked")
    )
    base_skills = sorted(
        sid
        for sid, s_eval in base_eval.get("skills", {}).items()
        if s_eval.get("status") in ("unlocked", "mastered")
    )
    return base_skills, base_domains


def _empty_celebrations_payload() -> Dict[str, Any]:
    return {
        "pending_home": {
            "has_any": False,
            "new_badge_keys": [],
            "new_domain_badge_ids": [],
            "first_mentor_skill_name": None,
        },
        "pending_map": {
            "has_any": False,
            "source_skill_ids": [],
            "new_badge_keys": [],
            "new_preview_skill_ids": [],
            "newly_unlocked_skill_ids": [],
            "newly_unlocked_domain_ids": [],
        },
    }


def _current_capability_snapshot(
    badges: List[Mapping[str, Any]],
    skills_out: List[Mapping[str, Any]],
    domains_out: List[Mapping[str, Any]],
) -> Dict[str, Any]:
    """Derive the watermark-comparable capability facts from an evaluated state."""
    earned_badge_keys = [_badge_key(b) for b in badges]
    earned_skill_ids = {b["id"] for b in badges if b.get("kind") == "skill"}
    preview_skill_ids = [
        s["id"]
        for s in skills_out
        if s.get("badge_tier") == "preview" and s["id"] not in earned_skill_ids
    ]
    gold_skills = [b for b in badges if b.get("kind") == "skill" and b.get("tier") == "gold"]
    return {
        "earned_badge_keys": earned_badge_keys,
        "preview_skill_ids": preview_skill_ids,
        "unlocked_skill_ids": sorted(
            s["id"] for s in skills_out if s.get("status") in ("unlocked", "mastered")
        ),
        "unlocked_domain_ids": sorted(d["id"] for d in domains_out if d.get("unlocked")),
        "has_mentor": bool(gold_skills),
        "first_mentor_skill_name": gold_skills[0]["name"] if gold_skills else None,
    }


def evaluate_celebrations_for_state(
    conn: sqlite3.Connection,
    learner_id: int,
    catalog: Dict[str, Any],
    badge_data: Mapping[str, Any],
    domains_out: List[Dict[str, Any]],
    skills_out: List[Dict[str, Any]],
    viewer_is_self: bool,
) -> Tuple[Dict[str, Any], Optional[Dict[str, Any]]]:
    """Compute pending Home/Map capability celebrations for the learner (self-view only)."""
    if not viewer_is_self:
        return _empty_celebrations_payload(), None

    earned_badges = list(badge_data.get("badges") or [])
    snap = _current_capability_snapshot(earned_badges, skills_out, domains_out)
    earned_badge_keys = snap["earned_badge_keys"]
    preview_skill_ids = snap["preview_skill_ids"]

    stored = _load_user_celebrations(conn, learner_id)
    if stored is None:
        # Existing pre-upgrade learner: seed silently to current state so no stale backlog fires.
        seeded = {
            "initialized": True,
            "home_seen_badge_keys": sorted(set(earned_badge_keys)),
            "home_seen_mentor": snap["has_mentor"],
            "map_seen_badge_keys": sorted(
                set(earned_badge_keys) | {f"skill:{sid}:preview" for sid in preview_skill_ids}
            ),
            "map_seen_unlocked_skills": snap["unlocked_skill_ids"],
            "map_seen_unlocked_domains": snap["unlocked_domain_ids"],
        }
        _save_user_celebrations(conn, learner_id, seeded)
        return _empty_celebrations_payload(), seeded

    # Resolve zero-progress baseline for fresh learners who have not opened the map yet.
    map_seen_skills_raw = stored.get("map_seen_unlocked_skills")
    map_seen_domains_raw = stored.get("map_seen_unlocked_domains")
    if map_seen_skills_raw is None or map_seen_domains_raw is None:
        base_skills, base_domains = _zero_progress_unlocks(catalog)
        if map_seen_skills_raw is None:
            map_seen_skills_raw = base_skills
        if map_seen_domains_raw is None:
            map_seen_domains_raw = base_domains

    home_seen_badges = set(stored.get("home_seen_badge_keys") or [])
    home_seen_mentor = bool(stored.get("home_seen_mentor", False))
    map_seen_badges = set(stored.get("map_seen_badge_keys") or [])
    map_seen_skills = set(map_seen_skills_raw)
    map_seen_domains = set(map_seen_domains_raw)

    # Pending Home: new badges, new domain completions, first Peer Mentor unlock.
    home_new_badge_keys = [k for k in earned_badge_keys if k not in home_seen_badges]
    home_new_domain_ids = [
        b["id"]
        for b in earned_badges
        if b.get("kind") == "domain" and _badge_key(b) not in home_seen_badges
    ]
    mentor_unlock_name = (
        snap["first_mentor_skill_name"] if (snap["has_mentor"] and not home_seen_mentor) else None
    )
    pending_home = {
        "has_any": bool(home_new_badge_keys or mentor_unlock_name),
        "new_badge_keys": home_new_badge_keys,
        "new_domain_badge_ids": home_new_domain_ids,
        "first_mentor_skill_name": mentor_unlock_name,
    }

    # Pending Map: badge stamps, 2.0 previews, newly unlocked nodes/domains.
    map_new_badge_keys = [k for k in earned_badge_keys if k not in map_seen_badges]
    map_new_preview_ids = [
        sid
        for sid in preview_skill_ids
        if f"skill:{sid}:preview" not in map_seen_badges
        and f"skill:{sid}:solid" not in map_seen_badges
        and f"skill:{sid}:gold" not in map_seen_badges
    ]
    newly_unlocked_skills = [sid for sid in snap["unlocked_skill_ids"] if sid not in map_seen_skills]
    newly_unlocked_domains = [
        did for did in snap["unlocked_domain_ids"] if did not in map_seen_domains
    ]
    map_source_skill_ids = [
        b["id"]
        for b in earned_badges
        if b.get("kind") == "skill" and _badge_key(b) in map_new_badge_keys
    ] + map_new_preview_ids
    pending_map = {
        "has_any": bool(
            map_new_badge_keys
            or map_new_preview_ids
            or newly_unlocked_skills
            or newly_unlocked_domains
        ),
        "source_skill_ids": list(dict.fromkeys(map_source_skill_ids)),
        "new_badge_keys": map_new_badge_keys,
        "new_preview_skill_ids": map_new_preview_ids,
        "newly_unlocked_skill_ids": newly_unlocked_skills,
        "newly_unlocked_domain_ids": newly_unlocked_domains,
    }

    return {"pending_home": pending_home, "pending_map": pending_map}, stored


def acknowledge_celebrations(
    conn: sqlite3.Connection,
    user_id: int,
    catalog: Dict[str, Any],
    scope: str = "both",
    source_skill_ids: Optional[List[str]] = None,
) -> Dict[str, Any]:
    """Advance the Home and/or Map celebration watermark for user_id.

    `source_skill_ids` is accepted for backward compatibility with older clients and
    validated by the route, but no replay record is kept anymore.
    """
    from lc_engine.ledger.state import build_learner_state

    clean_scope = str(scope or "both").strip().lower()
    if clean_scope not in ("home", "map", "both"):
        raise ValidationError("scope must be 'home', 'map', or 'both'.")

    with DB_LOCK:
        state = build_learner_state(
            conn, user_id, catalog, include_approvers=False, viewer_is_self=True
        )
        stored = _load_user_celebrations(conn, user_id) or {}
        snap = _current_capability_snapshot(
            list(state.get("badges") or []), state["skills"], state["domains"]
        )

        if clean_scope in ("home", "both"):
            # Keep currently earned keys recorded (re-celebrate only if an unseen tier is earned).
            stored["home_seen_badge_keys"] = sorted(set(snap["earned_badge_keys"]))
            stored["home_seen_mentor"] = bool(
                stored.get("home_seen_mentor", False) or snap["has_mentor"]
            )

        if clean_scope in ("map", "both"):
            stored["map_seen_badge_keys"] = sorted(
                set(snap["earned_badge_keys"])
                | {f"skill:{sid}:preview" for sid in snap["preview_skill_ids"]}
            )
            stored["map_seen_unlocked_skills"] = snap["unlocked_skill_ids"]
            stored["map_seen_unlocked_domains"] = snap["unlocked_domain_ids"]

        stored["initialized"] = True
        _save_user_celebrations(conn, user_id, stored)

        updated = build_learner_state(
            conn, user_id, catalog, include_approvers=False, viewer_is_self=True
        )
    return updated["celebrations"]
