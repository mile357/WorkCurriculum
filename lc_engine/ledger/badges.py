"""Non-fungible Skill Badges (3.0 solid / 4.0 gold) and Domain Completion Badges (3.0+ solid)."""

from __future__ import annotations

import sqlite3
from collections import defaultdict
from typing import Any, Dict, List, Mapping, Tuple

from lc_engine.ledger.standings import _evaluate_graph, get_learner_standings


def compute_earned_badges(
    catalog: Dict[str, Any],
    standings: Mapping[str, Mapping[str, Any]],
    eval_res: Mapping[str, Any],
) -> Dict[str, Any]:
    """Compute earned skill badges (3.0+ solid, 4.0 gold) and domain badges (all enabled skills 3.0+, solid only).

    Respects effective_level (so conditionally suspended skills are excluded while paused)
    and orders badges deterministically by most recently earned first.
    """
    domains_map = catalog.get("domains", {})
    skills_map = catalog.get("skills", {})
    eval_skills = eval_res.get("skills", {})

    skill_badges_by_id: Dict[str, Dict[str, Any]] = {}
    domain_skill_ids: Dict[str, List[str]] = defaultdict(list)

    for sid, s_def in skills_map.items():
        dom_id = str(s_def.get("domain_id") or "")
        if dom_id in domains_map:
            domain_skill_ids[dom_id].append(sid)

        s_eval = eval_skills.get(sid, {})
        effective = float(s_eval.get("effective_level", 0.0))
        if effective < 3.0:
            continue

        standing = standings.get(sid) or {}
        tier = "gold" if effective >= 4.0 else "solid"
        earned_at = (
            standing.get("earned_4_at")
            if tier == "gold"
            else standing.get("earned_3_at")
        ) or standing.get("earned_3_at") or ""

        d_def = domains_map.get(dom_id, {})
        badge = {
            "id": sid,
            "kind": "skill",
            "tier": tier,
            "name": s_def.get("name", sid),
            "domain_id": dom_id,
            "domain_name": d_def.get("name", dom_id),
            "domain_icon": d_def.get("icon", "circle"),
            "badge_icon": s_def.get("badge_icon") or None,
            "level": effective,
            "earned_at": str(earned_at),
            "_earned_3_at": str(standing.get("earned_3_at") or earned_at or ""),
        }
        skill_badges_by_id[sid] = badge

    domain_badges_by_id: Dict[str, Dict[str, Any]] = {}
    for did, d_def in domains_map.items():
        sids = domain_skill_ids.get(did, [])
        if not sids:
            continue
        if not all(sid in skill_badges_by_id for sid in sids):
            continue
        # Domain badge is earned when the final enabled skill in the domain reaches 3.0+
        # (solid tier only — no gold domain badges to avoid completionist grind).
        domain_earned_at = max(
            (skill_badges_by_id[sid].get("_earned_3_at") or "")
            for sid in sids
        )
        domain_badges_by_id[did] = {
            "id": did,
            "kind": "domain",
            "tier": "solid",
            "name": d_def.get("name", did),
            "short_name": d_def.get("short_name", d_def.get("name", did)),
            "domain_id": did,
            "domain_name": d_def.get("name", did),
            "domain_icon": d_def.get("icon", "circle"),
            "badge_icon": d_def.get("badge_icon") or None,
            "skill_count": len(sids),
            "earned_at": str(domain_earned_at),
        }

    all_badges: List[Dict[str, Any]] = []
    for b in domain_badges_by_id.values():
        all_badges.append(dict(b))
    for b in skill_badges_by_id.values():
        cleaned = {k: v for k, v in b.items() if not k.startswith("_")}
        all_badges.append(cleaned)

    def _badge_sort_key(item: Dict[str, Any]) -> Tuple[Any, ...]:
        # Primary: most recently earned first (descending ISO timestamp)
        # Tie-breakers when two badges share exact timestamp (e.g., final skill unlocks domain badge):
        # domain badge before skill badge, then gold before solid, then alphabetical name.
        earned_ts = str(item.get("earned_at") or "")
        is_domain = 1 if item.get("kind") == "domain" else 0
        tier_rank = 2 if item.get("tier") == "gold" else 1
        return (earned_ts, is_domain, tier_rank)

    all_badges.sort(key=lambda b: str(b.get("name") or "").lower())
    all_badges.sort(key=_badge_sort_key, reverse=True)

    return {
        "badges": all_badges,
        "domain_badges_by_id": domain_badges_by_id,
        "skill_badges_by_id": {
            sid: {k: v for k, v in b.items() if not k.startswith("_")}
            for sid, b in skill_badges_by_id.items()
        },
    }


def get_learner_recent_badges(
    conn: sqlite3.Connection,
    learner_id: int,
    catalog: Dict[str, Any],
    limit: int = 12,
) -> Tuple[List[Dict[str, Any]], int]:
    """Return minimal recent earned badges (up to limit) and total earned badge count for a learner."""
    standings = get_learner_standings(conn, learner_id)
    if not standings:
        return [], 0
    achieved_levels = {
        sid: data["achieved_level"]
        for sid, data in standings.items()
        if data["achieved_level"] > 0.0
    }
    eval_res = _evaluate_graph(catalog, achieved_levels)
    badge_data = compute_earned_badges(catalog, standings, eval_res)
    all_badges = badge_data["badges"]
    trimmed = [
        {
            "id": b["id"],
            "kind": b["kind"],
            "tier": b["tier"],
            "name": b["name"],
            "domain_id": b["domain_id"],
            "domain_icon": b.get("domain_icon", "circle"),
            "badge_icon": b.get("badge_icon"),
            "earned_at": b.get("earned_at", ""),
        }
        for b in all_badges[: max(0, int(limit))]
    ]
    return trimmed, len(all_badges)
