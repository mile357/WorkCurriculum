"""Endorsement ledger package: Marzano 0.0-4.0 standings, badges, capability celebrations,
endorsements, knowledge-check placements, rollbacks, and evaluated learner state.

Split from the former monolithic `lc_engine/ledger.py`. Every public name is re-exported
here so `from lc_engine import ledger` and `from lc_engine.ledger import ...` keep working.

WorkCurriculum is de-gamified: there are no XP points, Character Levels, Rank Titles, or
XP sparklines anywhere in the ledger or API (see docs/CONTRACTS.md §2.2).
"""

from __future__ import annotations

from lc_engine.ledger.standings import (
    _evaluate_graph,
    _fetch_active_endorsements_for_learner,
    _find_owner_tree_id,
    _first_threshold_reached_at,
    _skill_is_unlocked_l4,
    compute_skill_standing,
    get_active_skill_ids,
    get_learner_achieved_levels,
    get_learner_standings,
    get_user_tree_preferences,
    level_to_x2,
    resolve_user_visible_tree_ids,
    set_user_tree_visibility,
    toggle_active_skill,
    x2_to_level,
)
from lc_engine.ledger.badges import compute_earned_badges, get_learner_recent_badges
from lc_engine.ledger.celebrations import (
    LEGACY_CELEBRATION_KEYS,
    _badge_key,
    _empty_celebrations_payload,
    _load_user_celebrations,
    _save_user_celebrations,
    acknowledge_celebrations,
    evaluate_celebrations_for_state,
)
from lc_engine.ledger.endorsements import get_eligible_approvers_by_skill, grant_endorsement
from lc_engine.ledger.placements import (
    get_latest_placement_submission,
    list_pending_placements,
    review_placement_submission,
    submit_placement_quiz,
)
from lc_engine.ledger.rollbacks import (
    _parse_iso_dt,
    _select_rollback_endorsements,
    commit_rollback,
    get_audit_log,
    preview_rollback,
    undo_rollback,
)
from lc_engine.ledger.state import (
    build_learner_state,
    compute_progress_summary,
    list_admin_users_with_stats,
)

__all__ = [
    # standings
    "compute_skill_standing",
    "get_active_skill_ids",
    "get_learner_achieved_levels",
    "get_learner_standings",
    "get_user_tree_preferences",
    "level_to_x2",
    "resolve_user_visible_tree_ids",
    "set_user_tree_visibility",
    "toggle_active_skill",
    "x2_to_level",
    # badges
    "compute_earned_badges",
    "get_learner_recent_badges",
    # celebrations
    "LEGACY_CELEBRATION_KEYS",
    "acknowledge_celebrations",
    "evaluate_celebrations_for_state",
    # endorsements
    "get_eligible_approvers_by_skill",
    "grant_endorsement",
    # placements
    "get_latest_placement_submission",
    "list_pending_placements",
    "review_placement_submission",
    "submit_placement_quiz",
    # rollbacks
    "commit_rollback",
    "get_audit_log",
    "preview_rollback",
    "undo_rollback",
    # state
    "build_learner_state",
    "compute_progress_summary",
    "list_admin_users_with_stats",
]
