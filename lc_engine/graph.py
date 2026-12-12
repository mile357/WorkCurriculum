"""Composable unlock-rule evaluator, cycle detector, and catalog validator."""

from __future__ import annotations

import os
import re
import urllib.parse
from typing import Any, Optional

_CONTROL_CHARS_RE = re.compile(r"[\x00-\x1f\x7f]")

_VALID_SCALE_KEYS = {"2.0", "3.0", "4.0"}
_VALID_HALF_STEPS = {0.5, 1.0, 1.5, 2.0, 2.5, 3.0, 3.5, 4.0}
_VALID_QUIZ_LEVELS = {0.0, 0.5, 1.0, 1.5, 2.0, 2.5, 3.0}
_VALID_QUIZ_V2_MAX_LEVELS = {0.5, 1.0, 1.5, 2.0}
_VALID_SKILL_TYPES = {"capability", "work_activity", "habit"}
_VALID_RESOURCE_TYPES = {"book", "video", "guide", "interactive", "runbook", "sandbox", "internal"}
_OPTIONAL_URL_RESOURCE_TYPES = {"book", "internal", "runbook", "sandbox"}
_INTERNAL_HOST_CHECK_RESOURCE_TYPES = {"internal", "runbook", "sandbox"}
_VALID_AGE_BANDS = {"8-12", "12-18", "all-ages"}
_VALID_EXPERIENCE_LEVELS = {"foundational", "practitioner", "senior", "all-levels"}
_VALID_RESOURCE_LEVELS = {"2.0", "3.0", "4.0"}
MIN_RING = 1
MAX_RING = 20


def _is_number(val: Any) -> bool:
    return isinstance(val, (int, float)) and not isinstance(val, bool)


def _is_valid_ring(val: Any) -> bool:
    return isinstance(val, int) and not isinstance(val, bool) and MIN_RING <= val <= MAX_RING


def is_empty_unlock_rule(rule: Any) -> bool:
    """Return True if an unlock_rules value represents Day-1 unlocked (empty)."""
    if rule is None:
        return True
    if isinstance(rule, dict):
        if len(rule) == 0:
            return True
        if "all_of" in rule and isinstance(rule["all_of"], list) and len(rule["all_of"]) == 0:
            return True
        if "any_of" in rule and isinstance(rule["any_of"], list) and len(rule["any_of"]) == 0:
            return True
    return False


def get_quiz_schema_version(quiz: Optional[dict[str, Any]]) -> Optional[int]:
    """Return quiz schema version (2 if v2 / skill_checks present, 1 for legacy v1, None if absent)."""
    if not isinstance(quiz, dict):
        return None
    if quiz.get("schema_version") == 2 or "skill_checks" in quiz:
        return 2
    return 1


def get_quiz_covered_skill_ids(quiz: Optional[dict[str, Any]]) -> set[str]:
    """Return set of skill_ids covered by a v1 or v2 quiz payload."""
    if not isinstance(quiz, dict):
        return set()
    covered: set[str] = set()
    if get_quiz_schema_version(quiz) == 2:
        for sc in quiz.get("skill_checks") or []:
            if isinstance(sc, dict) and sc.get("skill_id"):
                qs = sc.get("questions")
                if isinstance(qs, list) and len(qs) > 0:
                    covered.add(str(sc["skill_id"]))
    else:
        for q in quiz.get("questions") or []:
            if isinstance(q, dict) and q.get("skill_id"):
                covered.add(str(q["skill_id"]))
    return covered


def validate_skill_type(skill_type: Any, context_label: str) -> list[str]:
    """Validate optional skill_type ('capability', 'work_activity', or 'habit')."""
    if skill_type is None:
        return []
    if not isinstance(skill_type, str) or skill_type not in _VALID_SKILL_TYPES:
        return [
            f"{context_label}: 'skill_type' must be 'capability' or 'habit' or 'work_activity' (got {skill_type!r})."
        ]
    return []


def validate_work_context(work_context: Any, context_label: str) -> list[str]:
    """Validate optional work_context (list of up to 20 non-empty strings, max 240 chars each)."""
    if work_context is None:
        return []
    if not isinstance(work_context, list):
        return [f"{context_label}: 'work_context' must be a list of non-empty strings."]
    errors: list[str] = []
    if len(work_context) > 20:
        errors.append(f"{context_label}: 'work_context' exceeds maximum of 20 items (got {len(work_context)}).")
    for idx, item in enumerate(work_context):
        if not isinstance(item, str) or not item.strip():
            errors.append(f"{context_label}.work_context[{idx}]: must be a non-empty string.")
        elif len(item.strip()) > 240:
            errors.append(
                f"{context_label}.work_context[{idx}]: exceeds maximum length of 240 characters."
            )
    return errors


def validate_peer_mentorable(peer_mentorable: Any, context_label: str) -> list[str]:
    """Validate optional peer_mentorable boolean flag."""
    if peer_mentorable is None:
        return []
    if not isinstance(peer_mentorable, bool):
        return [f"{context_label}: 'peer_mentorable' must be a boolean (got {peer_mentorable!r})."]
    return []


def validate_experience_level(experience_level: Any, context_label: str) -> list[str]:
    """Validate optional experience_level string."""
    if experience_level is None:
        return []
    if not isinstance(experience_level, str) or experience_level not in _VALID_EXPERIENCE_LEVELS:
        return [
            f"{context_label}: 'experience_level' must be one of {sorted(_VALID_EXPERIENCE_LEVELS)} (got {experience_level!r})."
        ]
    return []


def _hostname_matches_allowlist(hostname: str, allowlist_raw: str) -> bool:
    """Return True if lowercase `hostname` matches a comma-separated allowlist (exact or `*.suffix`)."""
    host = hostname.strip().lower().rstrip(".")
    if not host:
        return False
    for raw_entry in allowlist_raw.split(","):
        pat = raw_entry.strip().lower().rstrip(".")
        if not pat:
            continue
        if pat.startswith("*."):
            suffix = pat[1:]  # e.g. '.corp.example'
            if len(suffix) > 1 and host.endswith(suffix) and len(host) > len(suffix):
                return True
        elif host == pat:
            return True
    return False


def validate_skill_resources(resources: Any, context_label: str) -> list[str]:
    """Validate optional skill resources array and enforce https:// URL & internal host safety."""
    if resources is None:
        return []
    errors: list[str] = []
    if not isinstance(resources, list):
        return [f"{context_label}: 'resources' must be a list of objects."]

    internal_allowlist = os.environ.get("WC_INTERNAL_RESOURCE_HOSTS", "").strip()

    for idx, res in enumerate(resources):
        r_label = f"{context_label}.resources[{idx}]"
        if not isinstance(res, dict):
            errors.append(f"{r_label}: must be an object.")
            continue

        for req_str in ("title", "author_or_source", "duration_or_scope", "notes"):
            val = res.get(req_str)
            if not isinstance(val, str) or not val.strip():
                errors.append(f"{r_label}: missing or empty required field '{req_str}'.")

        rtype = res.get("type")
        if not isinstance(rtype, str) or rtype not in _VALID_RESOURCE_TYPES:
            errors.append(
                f"{r_label}: 'type' must be one of {sorted(_VALID_RESOURCE_TYPES)} (got {rtype!r})."
            )

        has_exp = "experience_level" in res and res.get("experience_level") is not None
        has_age = "age_band" in res and res.get("age_band") is not None
        if not has_exp and not has_age:
            errors.append(
                f"{r_label}: must include either 'experience_level' ({sorted(_VALID_EXPERIENCE_LEVELS)}) "
                f"or legacy 'age_band' ({sorted(_VALID_AGE_BANDS)})."
            )
        else:
            if has_exp:
                exp_val = res.get("experience_level")
                if not isinstance(exp_val, str) or exp_val not in _VALID_EXPERIENCE_LEVELS:
                    errors.append(
                        f"{r_label}: 'experience_level' must be one of {sorted(_VALID_EXPERIENCE_LEVELS)} (got {exp_val!r})."
                    )
            if has_age:
                age_band = res.get("age_band")
                if not isinstance(age_band, str) or age_band not in _VALID_AGE_BANDS:
                    errors.append(
                        f"{r_label}: 'age_band' must be one of {sorted(_VALID_AGE_BANDS)} (got {age_band!r})."
                    )

        covers = res.get("covers_levels")
        if not isinstance(covers, list) or len(covers) == 0:
            errors.append(
                f"{r_label}: 'covers_levels' must be a non-empty list subset of ['2.0', '3.0', '4.0']."
            )
        else:
            invalid_lvls = [
                lv for lv in covers if not isinstance(lv, str) or lv not in _VALID_RESOURCE_LEVELS
            ]
            if invalid_lvls:
                errors.append(
                    f"{r_label}: 'covers_levels' contains invalid values {invalid_lvls!r}; allowed: ['2.0', '3.0', '4.0']."
                )

        url = res.get("url")
        url_required = rtype not in _OPTIONAL_URL_RESOURCE_TYPES
        if url_required:
            if not isinstance(url, str) or not url.strip():
                errors.append(f"{r_label}: 'url' is required when type is {rtype!r}.")
        if url is not None:
            if not isinstance(url, str):
                errors.append(f"{r_label}: 'url' must be a string (got {type(url).__name__}).")
            elif url.strip() != "":
                cleaned_url = url.strip()
                parsed_url = urllib.parse.urlparse(cleaned_url)
                if (
                    _CONTROL_CHARS_RE.search(url)
                    or parsed_url.scheme != "https"
                    or not parsed_url.netloc
                    or not parsed_url.hostname
                    or parsed_url.username is not None
                    or parsed_url.password is not None
                    or any(ch.isspace() for ch in cleaned_url)
                ):
                    errors.append(
                        f"{r_label}: 'url' must start with 'https://' and include a valid host without credentials or control characters (got {url!r})."
                    )
                elif (
                    internal_allowlist
                    and rtype in _INTERNAL_HOST_CHECK_RESOURCE_TYPES
                    and not _hostname_matches_allowlist(parsed_url.hostname, internal_allowlist)
                ):
                    errors.append(
                        f"{r_label}: host '{parsed_url.hostname.lower()}' is not permitted by WC_INTERNAL_RESOURCE_HOSTS."
                    )

        isbn = res.get("isbn")
        if isbn is not None and not isinstance(isbn, str):
            errors.append(f"{r_label}: 'isbn' must be a string when present.")

        co_rev = res.get("co_review_recommended")
        if co_rev is not None and not isinstance(co_rev, bool):
            errors.append(f"{r_label}: 'co_review_recommended' must be a boolean when present.")

    return errors


def _select_ring_domains(
    enabled_domains: dict[str, dict[str, Any]],
    ring: int,
    core_only: bool,
    has_core_pack: bool,
    pack_id: Optional[str] = None,
) -> list[dict[str, Any]]:
    """Select enabled domains in `ring`, filtering by explicit pack_id or legacy core_only."""
    target_pack = str(pack_id).strip() if isinstance(pack_id, str) and pack_id.strip() else None
    use_core = (target_pack is None) and bool(core_only) and has_core_pack
    selected: list[dict[str, Any]] = []
    for did, dom in enabled_domains.items():
        if dom.get("ring") != ring:
            continue
        if target_pack is not None:
            if dom.get("pack_id") != target_pack:
                continue
        else:
            # Individual (`ind-*`) tracks never affect shared unscoped ring_breadth checks.
            if dom.get("is_individual") or str(did).startswith("ind-"):
                continue
        if use_core and dom.get("pack_id") != "core":
            continue
        selected.append(dom)

    def _sort_key(d: dict[str, Any]) -> tuple[int, str, str]:
        try:
            order_val = int(d.get("order", 999))
        except (TypeError, ValueError):
            order_val = 999
        return (order_val, str(d.get("name") or d.get("id") or "").lower(), str(d.get("id") or ""))

    selected.sort(key=_sort_key)
    return selected


def _catalog_has_core_domains(domains_in: dict[str, dict[str, Any]]) -> bool:
    """Return True if any domain in catalog belongs to pack_id == 'core'."""
    return any(isinstance(d, dict) and d.get("pack_id") == "core" for d in domains_in.values())


def _dedup_preserve_order(items: list[str]) -> list[str]:
    seen: set[str] = set()
    out: list[str] = []
    for item in items:
        if item not in seen:
            seen.add(item)
            out.append(item)
    return out


_MAX_RULE_DEPTH = 32


def _eval_rule_node(
    rule: Any,
    enabled_domains: dict[str, dict[str, Any]],
    enabled_skills: dict[str, dict[str, Any]],
    disabled_domains: set[str],
    disabled_skills: set[str],
    unlocked_domains: set[str],
    effective_level: dict[str, float],
    has_core_pack: bool = False,
    depth: int = 0,
    skills_by_domain: Optional[dict[str, list[str]]] = None,
    ring_domains_cache: Optional[dict[tuple[int, bool, Optional[str]], list[dict[str, Any]]]] = None,
) -> tuple[bool, list[str]]:
    """Evaluate a recursive unlock_rules node, returning (is_met, unmet_reasons)."""
    if depth > _MAX_RULE_DEPTH:
        return False, ["Unlock rule nesting exceeds maximum depth"]
    if rule is None:
        return True, []
    if not isinstance(rule, dict) or len(rule) == 0:
        return True, []

    if "all_of" in rule:
        children = rule["all_of"]
        if not isinstance(children, list) or len(children) == 0:
            return True, []
        unmet: list[str] = []
        all_ok = True
        for child in children:
            ok, reasons = _eval_rule_node(
                child,
                enabled_domains,
                enabled_skills,
                disabled_domains,
                disabled_skills,
                unlocked_domains,
                effective_level,
                has_core_pack=has_core_pack,
                depth=depth + 1,
                skills_by_domain=skills_by_domain,
                ring_domains_cache=ring_domains_cache,
            )
            if not ok:
                all_ok = False
                unmet.extend(reasons)
        return all_ok, _dedup_preserve_order(unmet)

    if "any_of" in rule:
        children = rule["any_of"]
        if not isinstance(children, list) or len(children) == 0:
            return True, []
        branch_summaries: list[str] = []
        for child in children:
            ok, reasons = _eval_rule_node(
                child,
                enabled_domains,
                enabled_skills,
                disabled_domains,
                disabled_skills,
                unlocked_domains,
                effective_level,
                has_core_pack=has_core_pack,
                depth=depth + 1,
                skills_by_domain=skills_by_domain,
                ring_domains_cache=ring_domains_cache,
            )
            if ok:
                return True, []
            if reasons:
                branch_summaries.append(" & ".join(reasons))
        if branch_summaries:
            return False, [f"Any of: {' OR '.join(_dedup_preserve_order(branch_summaries))}"]
        return False, ["Unmet alternative requirement"]

    rtype = rule.get("type")
    is_soft = bool(rule.get("soft", False))
    if rtype == "skill_min":
        sid = str(rule.get("skill_id") or "")
        try:
            min_lvl = float(rule.get("min_level") or 0.0)
        except (TypeError, ValueError):
            return False, ["Invalid skill_min rule parameters"]
        if sid in disabled_skills:
            return True, []
        if sid not in enabled_skills:
            if is_soft:
                return True, []
            return False, [f"Missing prerequisite skill: {sid} (Level {min_lvl:.1f}+)"]
        cur = effective_level.get(sid, 0.0)
        if cur >= min_lvl:
            return True, []
        skill_name = enabled_skills[sid].get("name") or sid
        return False, [f"Reach Level {min_lvl:.1f} in {skill_name}"]

    if rtype == "domain_count":
        did = str(rule.get("domain_id") or "")
        try:
            min_lvl = float(rule.get("min_level") or 0.0)
            req_count = int(rule.get("count") or 1)
        except (TypeError, ValueError):
            return False, ["Invalid domain_count rule parameters"]
        if did in disabled_domains:
            return True, []
        if did not in enabled_domains:
            if is_soft:
                return True, []
            return False, [f"Missing prerequisite domain: {did}"]
        if skills_by_domain is not None:
            cur_count = sum(
                1 for sid in skills_by_domain.get(did, ()) if effective_level.get(sid, 0.0) >= min_lvl
            )
        else:
            cur_count = sum(
                1
                for sid, sk in enabled_skills.items()
                if sk.get("domain_id") == did and effective_level.get(sid, 0.0) >= min_lvl
            )
        if cur_count >= req_count:
            return True, []
        dom_name = enabled_domains[did].get("name") or did
        return False, [
            f"{req_count} skills in {dom_name} at Level {min_lvl:.1f}+ ({cur_count}/{req_count})"
        ]

    if rtype == "domain_unlocked":
        did = str(rule.get("domain_id") or "")
        if did in disabled_domains:
            return True, []
        if did not in enabled_domains:
            if is_soft:
                return True, []
        if did in unlocked_domains:
            return True, []
        dom_name = enabled_domains.get(did, {}).get("name") or did
        return False, [f"Unlock {dom_name} domain"]

    if rtype == "ring_breadth":
        ring_val = rule.get("ring")
        if not _is_valid_ring(ring_val):
            return False, [f"Invalid ring_breadth ring: {ring_val!r}"]
        try:
            min_lvl = float(rule.get("min_level") or 0.0)
            req_count = int(rule.get("count_per_domain") or 1)
        except (TypeError, ValueError):
            return False, ["Invalid ring_breadth rule parameters"]
        core_only = rule.get("core_only", True)
        if core_only is None:
            core_only = True
        rule_pack_id = rule.get("pack_id")
        pack_filter = rule_pack_id if isinstance(rule_pack_id, str) else None
        if ring_domains_cache is not None:
            rkey = (ring_val, bool(core_only), pack_filter)
            target_domains = ring_domains_cache.get(rkey)
            if target_domains is None:
                target_domains = _select_ring_domains(
                    enabled_domains,
                    ring_val,
                    bool(core_only),
                    has_core_pack,
                    pack_id=pack_filter,
                )
                ring_domains_cache[rkey] = target_domains
        else:
            target_domains = _select_ring_domains(
                enabled_domains,
                ring_val,
                bool(core_only),
                has_core_pack,
                pack_id=pack_filter,
            )
        if not target_domains:
            return True, []

        ready_count = 0
        remaining_names: list[str] = []
        for dom in target_domains:
            did = str(dom.get("id") or "")
            if skills_by_domain is not None:
                dom_count = sum(
                    1 for sid in skills_by_domain.get(did, ()) if effective_level.get(sid, 0.0) >= min_lvl
                )
            else:
                dom_count = sum(
                    1
                    for sid, sk in enabled_skills.items()
                    if sk.get("domain_id") == did and effective_level.get(sid, 0.0) >= min_lvl
                )
            if dom_count >= req_count:
                ready_count += 1
            else:
                remaining_names.append(str(dom.get("name") or did))

        if not remaining_names:
            return True, []

        total = len(target_domains)
        ring_label = "Ring 1 Foundations" if ring_val == 1 else f"Ring {ring_val} Breadth"
        skill_word = "skill" if req_count == 1 else "skills"
        rem_text = ", ".join(remaining_names)
        return False, [
            f"{ring_label} ({req_count}+ {skill_word} at {min_lvl:.1f} in each domain): "
            f"{ready_count}/{total} ready — pick any {req_count} in {rem_text}"
        ]

    return False, [f"Unsupported unlock rule: {rtype!r}"]


def _compute_ring_breadth_summary(
    enabled_domains: dict[str, dict[str, Any]],
    enabled_skills: dict[str, dict[str, Any]],
    effective_level: dict[str, float],
    has_core_pack: bool,
    pack_id: Optional[str] = None,
    skills_by_domain: Optional[dict[str, list[str]]] = None,
) -> dict[str, dict[str, Any]]:
    """Compute top-level Ring 1 breadth milestone summary for UI HUD & /api/state."""
    target_pack = pack_id
    if target_pack is None and not has_core_pack:
        if any(
            isinstance(d, dict) and d.get("ring") == 1 and d.get("pack_id") == "life-ring-1"
            for d in enabled_domains.values()
        ):
            target_pack = "life-ring-1"
    ring1_domains = _select_ring_domains(
        enabled_domains,
        ring=1,
        core_only=True,
        has_core_pack=has_core_pack,
        pack_id=target_pack,
    )
    per_domain: dict[str, dict[str, int]] = {}
    domains_at_2 = 0
    domains_at_3 = 0

    for dom in ring1_domains:
        did = str(dom.get("id") or "")
        count_at_2 = 0
        count_at_3 = 0
        if skills_by_domain is not None:
            for sid in skills_by_domain.get(did, ()):
                eff = effective_level.get(sid, 0.0)
                if eff >= 2.0:
                    count_at_2 += 1
                if eff >= 3.0:
                    count_at_3 += 1
        else:
            for sid, sk in enabled_skills.items():
                if sk.get("domain_id") != did:
                    continue
                eff = effective_level.get(sid, 0.0)
                if eff >= 2.0:
                    count_at_2 += 1
                if eff >= 3.0:
                    count_at_3 += 1
        per_domain[did] = {"count_at_2": count_at_2, "count_at_3": count_at_3}
        if count_at_2 >= 2:
            domains_at_2 += 1
        if count_at_3 >= 1:
            domains_at_3 += 1

    total = len(ring1_domains)
    return {
        "1": {
            "core_domains_total": total,
            "domains_at_2": domains_at_2,
            "domains_at_3": domains_at_3,
            "roots_ready_2": total > 0 and domains_at_2 >= total,
            "proven_roots_3": total > 0 and domains_at_3 >= total,
            "per_domain": per_domain,
        }
    }


def _compute_ring_breadth_by_tree(
    catalog_trees: Any,
    enabled_domains: dict[str, dict[str, Any]],
    enabled_skills: dict[str, dict[str, Any]],
    effective_level: dict[str, float],
    skills_by_domain: Optional[dict[str, list[str]]] = None,
) -> dict[str, dict[str, dict[str, Any]]]:
    """Compute Ring 1 breadth summaries scoped strictly to each independent skill tree."""
    if not isinstance(catalog_trees, list) or not catalog_trees:
        return {}
    by_tree: dict[str, dict[str, dict[str, Any]]] = {}
    for tree in catalog_trees:
        if not isinstance(tree, dict):
            continue
        tid = str(tree.get("id") or "").strip()
        if not tid:
            continue
        dom_ids = set(str(d) for d in (tree.get("domain_ids") or []))
        tree_domains = {
            did: dom for did, dom in enabled_domains.items() if did in dom_ids
        }
        tree_has_core = _catalog_has_core_domains(tree_domains)
        by_tree[tid] = _compute_ring_breadth_summary(
            tree_domains,
            enabled_skills,
            effective_level,
            tree_has_core,
            skills_by_domain=skills_by_domain,
        )
    return by_tree


def evaluate_learner_graph(
    catalog: dict[str, Any],
    achieved_levels: Optional[dict[str, float]] = None,
) -> dict[str, Any]:
    """Run fixed-point unlock evaluation for domains and skills given achieved_levels."""
    raw_achieved = achieved_levels or {}
    domains_in = catalog.get("domains") or {}
    skills_in = catalog.get("skills") or {}
    has_core_pack = _catalog_has_core_domains(domains_in)

    disabled_domains: set[str] = set(catalog.get("disabled_domain_ids") or ())
    for did, dom in domains_in.items():
        if dom.get("disabled"):
            disabled_domains.add(did)

    disabled_skills: set[str] = set(catalog.get("disabled_skill_ids") or ())
    for sid, sk in skills_in.items():
        if sk.get("disabled") or sk.get("domain_id") in disabled_domains:
            disabled_skills.add(sid)

    enabled_domains: dict[str, dict[str, Any]] = {
        did: dom for did, dom in domains_in.items() if did not in disabled_domains
    }
    enabled_skills: dict[str, dict[str, Any]] = {}
    skills_by_domain: dict[str, list[str]] = {did: [] for did in enabled_domains}
    for sid, sk in skills_in.items():
        if sid not in disabled_skills:
            did = sk.get("domain_id")
            if did in enabled_domains:
                enabled_skills[sid] = sk
                skills_by_domain[did].append(sid)

    ring_domains_cache: dict[tuple[int, bool, Optional[str]], list[dict[str, Any]]] = {}

    unlocked_domains: set[str] = set()
    unlocked_skills: set[str] = set()
    effective_level: dict[str, float] = {sid: 0.0 for sid in enabled_skills}

    max_passes = len(enabled_domains) + len(enabled_skills) + 2
    for _ in range(max_passes):
        changed = False
        for did, dom in enabled_domains.items():
            if did in unlocked_domains:
                continue
            ok, _ = _eval_rule_node(
                dom.get("unlock_rules"),
                enabled_domains,
                enabled_skills,
                disabled_domains,
                disabled_skills,
                unlocked_domains,
                effective_level,
                has_core_pack=has_core_pack,
                skills_by_domain=skills_by_domain,
                ring_domains_cache=ring_domains_cache,
            )
            if ok:
                unlocked_domains.add(did)
                changed = True

        for sid, sk in enabled_skills.items():
            if sid in unlocked_skills:
                continue
            if sk.get("domain_id") not in unlocked_domains:
                continue
            ok, _ = _eval_rule_node(
                sk.get("unlock_rules"),
                enabled_domains,
                enabled_skills,
                disabled_domains,
                disabled_skills,
                unlocked_domains,
                effective_level,
                has_core_pack=has_core_pack,
                skills_by_domain=skills_by_domain,
                ring_domains_cache=ring_domains_cache,
            )
            if ok:
                unlocked_skills.add(sid)
                achieved = float(raw_achieved.get(sid, 0.0) or 0.0)
                effective_level[sid] = achieved
                changed = True

        if not changed:
            break

    domain_results: dict[str, dict[str, Any]] = {}
    for did, dom in enabled_domains.items():
        is_unlocked = did in unlocked_domains
        if is_unlocked:
            unmet_dom: list[str] = []
        else:
            _, unmet_dom = _eval_rule_node(
                dom.get("unlock_rules"),
                enabled_domains,
                enabled_skills,
                disabled_domains,
                disabled_skills,
                unlocked_domains,
                effective_level,
                has_core_pack=has_core_pack,
                skills_by_domain=skills_by_domain,
                ring_domains_cache=ring_domains_cache,
            )

        dom_skills = skills_by_domain.get(did, ())
        stats = {
            "total": len(dom_skills),
            "unlocked": sum(1 for sid in dom_skills if sid in unlocked_skills),
            "proficient": sum(1 for sid in dom_skills if effective_level.get(sid, 0.0) >= 3.0),
            "mastered": sum(1 for sid in dom_skills if effective_level.get(sid, 0.0) >= 4.0),
        }
        domain_results[did] = {
            "id": did,
            "unlocked": is_unlocked,
            "unmet_requirements": unmet_dom,
            "stats": stats,
        }

    skill_results: dict[str, dict[str, Any]] = {}
    for sid, sk in enabled_skills.items():
        did = str(sk.get("domain_id") or "")
        achieved = float(raw_achieved.get(sid, 0.0) or 0.0)
        is_unlocked = sid in unlocked_skills
        if is_unlocked:
            status = "unlocked"
            eff = achieved
            unmet_sk: list[str] = []
        else:
            status = "locked_suspended" if achieved > 0.0 else "locked"
            eff = 0.0
            unmet_sk = []
            if did not in unlocked_domains:
                dom_unmet = domain_results.get(did, {}).get("unmet_requirements") or []
                if dom_unmet:
                    unmet_sk.extend(dom_unmet)
                else:
                    dom_name = enabled_domains.get(did, {}).get("name") or did
                    unmet_sk.append(f"Unlock {dom_name} domain")
            _, own_unmet = _eval_rule_node(
                sk.get("unlock_rules"),
                enabled_domains,
                enabled_skills,
                disabled_domains,
                disabled_skills,
                unlocked_domains,
                effective_level,
                has_core_pack=has_core_pack,
                skills_by_domain=skills_by_domain,
                ring_domains_cache=ring_domains_cache,
            )
            unmet_sk.extend(own_unmet)
            unmet_sk = _dedup_preserve_order(unmet_sk)

        skill_results[sid] = {
            "id": sid,
            "domain_id": did,
            "status": status,
            "achieved_level": achieved,
            "effective_level": eff,
            "unmet_requirements": unmet_sk,
        }

    ring_breadth_by_tree = _compute_ring_breadth_by_tree(
        catalog.get("trees"),
        enabled_domains,
        enabled_skills,
        effective_level,
        skills_by_domain=skills_by_domain,
    )
    if ring_breadth_by_tree:
        primary_tid = (
            "life-curriculum"
            if "life-curriculum" in ring_breadth_by_tree
            else next(iter(ring_breadth_by_tree))
        )
        ring_breadth = ring_breadth_by_tree[primary_tid]
    else:
        ring_breadth = _compute_ring_breadth_summary(
            enabled_domains,
            enabled_skills,
            effective_level,
            has_core_pack,
            skills_by_domain=skills_by_domain,
        )

    return {
        "domains": domain_results,
        "skills": skill_results,
        "unlocked_domains": sorted(unlocked_domains),
        "unlocked_skills": sorted(unlocked_skills),
        "ring_breadth": ring_breadth,
        "ring_breadth_by_tree": ring_breadth_by_tree,
    }


def _collect_rule_deps(
    rule: Any,
    domains: Optional[dict[str, dict[str, Any]]] = None,
    has_core_pack: bool = False,
    depth: int = 0,
) -> list[tuple[str, str]]:
    """Collect structural dependency targets ('skill', id) and ('domain', id)."""
    if depth > _MAX_RULE_DEPTH or not isinstance(rule, dict):
        return []
    deps: list[tuple[str, str]] = []
    if "all_of" in rule and isinstance(rule["all_of"], list):
        for child in rule["all_of"]:
            deps.extend(
                _collect_rule_deps(child, domains=domains, has_core_pack=has_core_pack, depth=depth + 1)
            )
    if "any_of" in rule and isinstance(rule["any_of"], list):
        for child in rule["any_of"]:
            deps.extend(
                _collect_rule_deps(child, domains=domains, has_core_pack=has_core_pack, depth=depth + 1)
            )
    rtype = rule.get("type")
    if rtype == "skill_min" and rule.get("skill_id"):
        deps.append(("skill", str(rule["skill_id"])))
    elif rtype in ("domain_count", "domain_unlocked") and rule.get("domain_id"):
        deps.append(("domain", str(rule["domain_id"])))
    elif rtype == "ring_breadth" and domains is not None:
        ring_val = rule.get("ring")
        if _is_valid_ring(ring_val):
            core_only = rule.get("core_only", True)
            if core_only is None:
                core_only = True
            rule_pack_id = rule.get("pack_id")
            for dom in _select_ring_domains(
                domains,
                ring_val,
                bool(core_only),
                has_core_pack,
                pack_id=rule_pack_id if isinstance(rule_pack_id, str) else None,
            ):
                did = str(dom.get("id") or "")
                if did:
                    deps.append(("domain", did))
    return deps


def detect_cycles(catalog: dict[str, Any]) -> list[list[str]]:
    """Return list of dependency cycles across domains and skills, or [] if acyclic."""
    domains = catalog.get("domains") or {}
    skills = catalog.get("skills") or {}
    has_core_pack = _catalog_has_core_domains(domains)

    adj: dict[str, list[str]] = {}
    for did, dom in domains.items():
        node = f"domain:{did}"
        targets = []
        for kind, target_id in _collect_rule_deps(
            dom.get("unlock_rules"), domains=domains, has_core_pack=has_core_pack
        ):
            targets.append(f"{kind}:{target_id}")
        adj[node] = targets

    for sid, sk in skills.items():
        node = f"skill:{sid}"
        targets = []
        did = sk.get("domain_id")
        if did:
            targets.append(f"domain:{did}")
        for kind, target_id in _collect_rule_deps(
            sk.get("unlock_rules"), domains=domains, has_core_pack=has_core_pack
        ):
            targets.append(f"{kind}:{target_id}")
        adj[node] = targets

    color: dict[str, int] = {}  # 0=unvisited, 1=visiting, 2=done
    stack: list[str] = []
    cycles: list[list[str]] = []
    seen_cycle_sigs: set[tuple[str, ...]] = set()

    def _dfs(u: str) -> None:
        color[u] = 1
        stack.append(u)
        for v in adj.get(u, ()):
            state = color.get(v, 0)
            if state == 1:
                idx = stack.index(v)
                cyc = stack[idx:] + [v]
                sig = tuple(sorted(cyc[:-1]))
                if sig not in seen_cycle_sigs:
                    seen_cycle_sigs.add(sig)
                    cycles.append(cyc)
            elif state == 0 and v in adj:
                _dfs(v)
        stack.pop()
        color[u] = 2

    for node in sorted(adj.keys()):
        if color.get(node, 0) == 0:
            _dfs(node)

    return cycles


def _validate_rule_schema(
    rule: Any,
    context_label: str,
    domains: dict[str, Any],
    skills: dict[str, Any],
    domain_skill_counts: dict[str, int],
    errors: list[str],
    depth: int = 0,
) -> None:
    if depth > _MAX_RULE_DEPTH:
        errors.append(
            f"{context_label}: unlock_rules nesting exceeds maximum depth ({_MAX_RULE_DEPTH})."
        )
        return
    if rule is None:
        return
    if not isinstance(rule, dict):
        errors.append(f"{context_label}: unlock_rules must be an object or null.")
        return
    if len(rule) == 0:
        return

    if "all_of" in rule:
        if len(rule) > 1:
            errors.append(f"{context_label}: 'all_of' rule must not mix extra keys.")
        children = rule["all_of"]
        if not isinstance(children, list):
            errors.append(f"{context_label}: 'all_of' must be a list.")
            return
        for idx, child in enumerate(children):
            _validate_rule_schema(
                child,
                f"{context_label}.all_of[{idx}]",
                domains,
                skills,
                domain_skill_counts,
                errors,
                depth=depth + 1,
            )
        return

    if "any_of" in rule:
        if len(rule) > 1:
            errors.append(f"{context_label}: 'any_of' rule must not mix extra keys.")
        children = rule["any_of"]
        if not isinstance(children, list):
            errors.append(f"{context_label}: 'any_of' must be a list.")
            return
        for idx, child in enumerate(children):
            _validate_rule_schema(
                child,
                f"{context_label}.any_of[{idx}]",
                domains,
                skills,
                domain_skill_counts,
                errors,
                depth=depth + 1,
            )
        return

    rtype = rule.get("type")
    soft_val = rule.get("soft")
    if soft_val is not None and not isinstance(soft_val, bool):
        errors.append(f"{context_label}: 'soft' must be a boolean when present (got {soft_val!r}).")
    is_soft = bool(soft_val)

    if rtype == "skill_min":
        sid = rule.get("skill_id")
        min_lvl = rule.get("min_level")
        if not isinstance(sid, str) or not sid.strip():
            errors.append(f"{context_label}: skill_min requires non-empty 'skill_id'.")
        elif sid not in skills and not is_soft:
            errors.append(f"{context_label}: dangling skill_id '{sid}' in skill_min.")
        if not _is_number(min_lvl) or float(min_lvl) not in _VALID_HALF_STEPS:
            errors.append(
                f"{context_label}: skill_min 'min_level' must be a half-step in 0.5..4.0 (got {min_lvl!r})."
            )
    elif rtype == "domain_count":
        did = rule.get("domain_id")
        min_lvl = rule.get("min_level")
        count = rule.get("count")
        if not isinstance(did, str) or not did.strip():
            errors.append(f"{context_label}: domain_count requires non-empty 'domain_id'.")
        elif did not in domains and not is_soft:
            errors.append(f"{context_label}: dangling domain_id '{did}' in domain_count.")
        if not _is_number(min_lvl) or float(min_lvl) not in _VALID_HALF_STEPS:
            errors.append(
                f"{context_label}: domain_count 'min_level' must be a half-step in 0.5..4.0 (got {min_lvl!r})."
            )
        if isinstance(count, bool) or not isinstance(count, int) or count < 1:
            errors.append(f"{context_label}: domain_count 'count' must be a positive integer.")
        elif isinstance(did, str) and did in domains and count > domain_skill_counts.get(did, 0):
            errors.append(
                f"{context_label}: domain_count count={count} exceeds skill count ({domain_skill_counts.get(did, 0)}) in domain '{did}'."
            )
    elif rtype == "domain_unlocked":
        did = rule.get("domain_id")
        if not isinstance(did, str) or not did.strip():
            errors.append(f"{context_label}: domain_unlocked requires non-empty 'domain_id'.")
        elif did not in domains and not is_soft:
            errors.append(f"{context_label}: dangling domain_id '{did}' in domain_unlocked.")
    elif rtype == "ring_breadth":
        ring_val = rule.get("ring")
        min_lvl = rule.get("min_level")
        count_per = rule.get("count_per_domain")
        core_only = rule.get("core_only", True)
        pack_id_val = rule.get("pack_id")
        if not _is_valid_ring(ring_val):
            errors.append(
                f"{context_label}: ring_breadth 'ring' must be an integer between {MIN_RING} and {MAX_RING} (got {ring_val!r})."
            )
        if not _is_number(min_lvl) or float(min_lvl) not in _VALID_HALF_STEPS:
            errors.append(
                f"{context_label}: ring_breadth 'min_level' must be a half-step in 0.5..4.0 (got {min_lvl!r})."
            )
        if isinstance(count_per, bool) or not isinstance(count_per, int) or count_per < 1:
            errors.append(
                f"{context_label}: ring_breadth 'count_per_domain' must be an integer >= 1 (got {count_per!r})."
            )
        if core_only is not None and not isinstance(core_only, bool):
            errors.append(
                f"{context_label}: ring_breadth 'core_only' must be a boolean (got {core_only!r})."
            )
        if pack_id_val is not None and (not isinstance(pack_id_val, str) or not pack_id_val.strip()):
            errors.append(
                f"{context_label}: ring_breadth 'pack_id' must be a non-empty string when present (got {pack_id_val!r})."
            )
    else:
        errors.append(f"{context_label}: unknown unlock rule {rule!r}.")


def validate_unlock_rules(
    rule: Any,
    context_label: str,
    domains: dict[str, Any],
    skills: dict[str, Any],
    domain_skill_counts: Optional[dict[str, int]] = None,
) -> list[str]:
    """Validate an unlock_rules tree against the given domains/skills catalog."""
    if domain_skill_counts is None:
        counts: dict[str, int] = {did: 0 for did in domains}
        for sk in skills.values():
            if isinstance(sk, dict) and sk.get("domain_id") in counts:
                counts[sk["domain_id"]] += 1
    else:
        counts = domain_skill_counts
    errors: list[str] = []
    _validate_rule_schema(rule, context_label, domains, skills, counts, errors)
    return errors


def validate_quiz_v2(
    q_did: str,
    did: Any,
    quiz: dict[str, Any],
    domains: dict[str, Any],
    skills: dict[str, Any],
    disabled_skills: set[str],
    errors: list[str],
    allow_partial_coverage: bool = False,
) -> None:
    sv = quiz.get("schema_version")
    if isinstance(sv, bool) or sv != 2:
        errors.append(f"quiz '{q_did}': v2 quiz must have integer 'schema_version': 2 (got {sv!r}).")

    partial_flag = quiz.get("partial_coverage")
    if partial_flag is not None and not isinstance(partial_flag, bool):
        errors.append(
            f"quiz '{q_did}': 'partial_coverage' must be a boolean when present (got {partial_flag!r})."
        )
    allow_partial = bool(allow_partial_coverage or partial_flag is True)

    max_level = quiz.get("max_level")
    if not _is_number(max_level):
        errors.append(f"quiz '{q_did}': v2 quiz requires numeric 'max_level' <= 2.0 (got {max_level!r}).")
    else:
        max_f = float(max_level)
        if max_f > 2.0:
            errors.append(
                f"quiz '{q_did}': v2 quiz 'max_level' {max_f} exceeds strict maximum 2.0."
            )
        elif max_f not in _VALID_QUIZ_V2_MAX_LEVELS:
            errors.append(
                f"quiz '{q_did}': v2 quiz 'max_level' {max_f} must be a half-step in 0.5..2.0."
            )

    skill_checks = quiz.get("skill_checks")
    if not isinstance(skill_checks, list) or len(skill_checks) == 0:
        errors.append(f"quiz '{q_did}': v2 quiz 'skill_checks' must be a non-empty list.")
        return

    seen_skill_ids: set[str] = set()
    seen_question_ids: set[str] = set()

    for sidx, sc in enumerate(skill_checks):
        sc_label = f"quiz '{q_did}'.skill_checks[{sidx}]"
        if not isinstance(sc, dict):
            errors.append(f"{sc_label}: must be an object.")
            continue

        sc_sid = sc.get("skill_id")
        valid_skill = False
        if not isinstance(sc_sid, str) or not sc_sid.strip():
            errors.append(f"{sc_label}: missing or empty 'skill_id'.")
        elif sc_sid not in skills:
            errors.append(f"{sc_label}: dangling skill_id '{sc_sid}'.")
        elif isinstance(did, str) and skills[sc_sid].get("domain_id") != did:
            errors.append(
                f"{sc_label}: skill_id '{sc_sid}' belongs to domain '{skills[sc_sid].get('domain_id')}', not '{did}'."
            )
        elif sc_sid in seen_skill_ids:
            errors.append(f"{sc_label}: duplicate skill_id '{sc_sid}' in skill_checks.")
        else:
            seen_skill_ids.add(sc_sid)
            valid_skill = True

        criteria_count: Optional[int] = None
        if valid_skill:
            scale_obj = skills[sc_sid].get("scale")
            if isinstance(scale_obj, dict):
                lvl2 = scale_obj.get("2.0")
                if isinstance(lvl2, dict) and isinstance(lvl2.get("criteria"), list):
                    criteria_count = len(lvl2["criteria"])

        questions = sc.get("questions")
        if not isinstance(questions, list) or len(questions) == 0:
            errors.append(f"{sc_label}: 'questions' must be a non-empty list.")
            continue

        if criteria_count is not None and criteria_count == 4:
            if len(questions) != 4:
                errors.append(
                    f"{sc_label}: skill '{sc_sid}' has 4 bullets in scale['2.0'].criteria and requires 4 questions (got {len(questions)})."
                )
        elif criteria_count is not None and criteria_count > 4:
            if len(questions) < criteria_count:
                errors.append(
                    f"{sc_label}: skill '{sc_sid}' has {criteria_count} bullets in scale['2.0'].criteria and requires at least {criteria_count} questions (got {len(questions)})."
                )
        else:
            if len(questions) < 3 or len(questions) > 4:
                errors.append(
                    f"{sc_label}: must have 3-4 questions per skill (got {len(questions)})."
                )

        covered_criteria: set[int] = set()
        for qidx, q in enumerate(questions):
            q_label = f"{sc_label}.questions[{qidx}]"
            if not isinstance(q, dict):
                errors.append(f"{q_label}: must be an object.")
                continue

            qid = q.get("id")
            if not isinstance(qid, str) or not qid.strip():
                errors.append(f"{q_label}: missing or empty 'id'.")
            elif qid in seen_question_ids:
                errors.append(f"{q_label}: duplicate question id '{qid}'.")
            else:
                seen_question_ids.add(qid)

            if not isinstance(q.get("prompt"), str) or not q["prompt"].strip():
                errors.append(f"{q_label}: missing or empty 'prompt'.")

            if not isinstance(q.get("explanation"), str) or not q["explanation"].strip():
                errors.append(f"{q_label}: missing or empty 'explanation'.")

            c_idx = q.get("criterion_index")
            if isinstance(c_idx, bool) or not isinstance(c_idx, int) or c_idx < 0:
                errors.append(
                    f"{q_label}: 'criterion_index' must be a non-negative integer (got {c_idx!r})."
                )
            elif criteria_count is not None:
                if c_idx >= criteria_count:
                    errors.append(
                        f"{q_label}: 'criterion_index' {c_idx} out of range for scale['2.0'].criteria (len={criteria_count})."
                    )
                else:
                    covered_criteria.add(c_idx)

            crit_safety = q.get("critical_safety")
            if crit_safety is not None and not isinstance(crit_safety, bool):
                errors.append(
                    f"{q_label}: 'critical_safety' must be a boolean when present (got {crit_safety!r})."
                )

            options = q.get("options")
            if not isinstance(options, list) or len(options) == 0:
                errors.append(f"{q_label}: 'options' must be a non-empty list.")
                continue

            correct_count = 0
            unsure_count = 0
            non_unsure_count = 0
            seen_option_ids: set[str] = set()
            for oidx, opt in enumerate(options):
                o_label = f"{q_label}.options[{oidx}]"
                if not isinstance(opt, dict):
                    errors.append(f"{o_label}: must be an object.")
                    continue
                opt_id = opt.get("id")
                if not isinstance(opt_id, str) or not opt_id.strip():
                    errors.append(f"{o_label}: missing or empty 'id'.")
                else:
                    clean_oid = opt_id.strip()
                    if clean_oid in seen_option_ids:
                        errors.append(f"{o_label}: duplicate option id '{clean_oid}'.")
                    else:
                        seen_option_ids.add(clean_oid)
                if not isinstance(opt.get("label"), str) or not opt["label"].strip():
                    errors.append(f"{o_label}: missing or empty 'label'.")
                is_correct = opt.get("correct")
                if not isinstance(is_correct, bool):
                    errors.append(f"{o_label}: 'correct' must be a boolean (got {is_correct!r}).")
                elif is_correct:
                    correct_count += 1

                is_unsure = opt.get("is_unsure")
                if is_unsure is not None and not isinstance(is_unsure, bool):
                    errors.append(
                        f"{o_label}: 'is_unsure' must be a boolean when present (got {is_unsure!r})."
                    )
                if is_unsure is True:
                    unsure_count += 1
                    if is_correct is True:
                        errors.append(
                            f"{o_label}: 'is_unsure: true' option must not also have 'correct: true'."
                        )
                else:
                    non_unsure_count += 1

            if correct_count != 1:
                errors.append(
                    f"{q_label}: must have exactly 1 option with 'correct: true' (got {correct_count})."
                )
            if unsure_count != 1:
                errors.append(
                    f"{q_label}: must have exactly 1 option with 'is_unsure: true' (got {unsure_count})."
                )
            if non_unsure_count < 3 or non_unsure_count > 4:
                errors.append(
                    f"{q_label}: must have 3-4 non-unsure options plus 1 'is_unsure: true' option (got {non_unsure_count} non-unsure)."
                )

        if valid_skill and criteria_count is not None and criteria_count > 0:
            missing_criteria = sorted(set(range(criteria_count)) - covered_criteria)
            if missing_criteria:
                errors.append(
                    f"{sc_label}: skill '{sc_sid}' is missing questions covering scale['2.0'].criteria indices {missing_criteria}."
                )

    if not allow_partial and isinstance(did, str) and did in domains:
        enabled_domain_skills = {
            sid
            for sid, sk in skills.items()
            if isinstance(sk, dict)
            and sk.get("domain_id") == did
            and not sk.get("disabled")
            and sid not in disabled_skills
        }
        missing_skills = sorted(enabled_domain_skills - seen_skill_ids)
        if missing_skills:
            errors.append(
                f"quiz '{q_did}': v2 quiz must cover 100% of enabled skills in domain '{did}'; missing {missing_skills}."
            )


_validate_quiz_v2 = validate_quiz_v2


def validate_catalog(
    catalog: dict[str, Any],
    strict_v2: bool = False,
    allow_partial_quiz: bool = False,
) -> list[str]:
    """Validate packs, domains, skills, quizzes, scale keys, references, and DAG acyclicity."""
    errors: list[str] = []
    packs = catalog.get("packs") or {}
    domains = catalog.get("domains") or {}
    skills = catalog.get("skills") or {}
    quizzes = catalog.get("quizzes") or {}
    disabled_skills: set[str] = set(catalog.get("disabled_skill_ids") or ())
    for sid, sk in skills.items():
        if isinstance(sk, dict) and sk.get("disabled"):
            disabled_skills.add(sid)

    for pid, pack in packs.items():
        if not isinstance(pack, dict):
            errors.append(f"pack '{pid}': must be an object.")
            continue
        for field in ("id", "name", "version"):
            val = pack.get(field)
            if not isinstance(val, str) or not val.strip():
                errors.append(f"pack '{pid}': missing or empty required field '{field}'.")
        if pack.get("id") and pack.get("id") != pid:
            errors.append(f"pack '{pid}': id '{pack.get('id')}' does not match catalog key '{pid}'.")
        for ierr in pack.get("icon_errors") or []:
            errors.append(str(ierr))

    domain_skill_counts: dict[str, int] = {did: 0 for did in domains}
    for sk in skills.values():
        if isinstance(sk, dict) and sk.get("domain_id") in domain_skill_counts:
            domain_skill_counts[sk["domain_id"]] += 1

    for did, dom in domains.items():
        if not isinstance(dom, dict):
            errors.append(f"domain '{did}': must be an object.")
            continue
        for field in ("id", "name", "short_name", "description"):
            val = dom.get(field)
            if not isinstance(val, str) or not val.strip():
                errors.append(f"domain '{did}': missing or empty required field '{field}'.")
        if dom.get("id") and dom.get("id") != did:
            errors.append(f"domain '{did}': id '{dom.get('id')}' does not match key '{did}'.")
        ring = dom.get("ring")
        if not _is_valid_ring(ring):
            errors.append(
                f"domain '{did}': 'ring' must be an integer between {MIN_RING} and {MAX_RING} (got {ring!r})."
            )
        order = dom.get("order")
        if not _is_number(order):
            errors.append(f"domain '{did}': 'order' must be a number (got {order!r}).")
        _validate_rule_schema(
            dom.get("unlock_rules"),
            f"domain '{did}'",
            domains,
            skills,
            domain_skill_counts,
            errors,
        )

    for sid, sk in skills.items():
        if not isinstance(sk, dict):
            errors.append(f"skill '{sid}': must be an object.")
            continue
        for field in ("id", "domain_id", "name", "summary"):
            val = sk.get(field)
            if not isinstance(val, str) or not val.strip():
                errors.append(f"skill '{sid}': missing or empty required field '{field}'.")
        if sk.get("id") and sk.get("id") != sid:
            errors.append(f"skill '{sid}': id '{sk.get('id')}' does not match key '{sid}'.")
        did = sk.get("domain_id")
        if isinstance(did, str) and did and did not in domains:
            errors.append(f"skill '{sid}': dangling domain_id '{did}'.")
        if not _is_number(sk.get("order")):
            errors.append(f"skill '{sid}': 'order' must be a number (got {sk.get('order')!r}).")

        if "skill_type" in sk and sk.get("skill_type") is not None:
            errors.extend(validate_skill_type(sk.get("skill_type"), f"skill '{sid}'"))
            dom_obj = domains.get(did) if isinstance(did, str) else None
            if (
                isinstance(dom_obj, dict)
                and dom_obj.get("ring") == 1
                and is_empty_unlock_rule(sk.get("unlock_rules"))
                and sk.get("skill_type") == "habit"
            ):
                errors.append(
                    f"skill '{sid}': Ring 1 Day-1 root skill cannot have skill_type='habit' (must be 'capability')."
                )

        if "resources" in sk and sk.get("resources") is not None:
            errors.extend(validate_skill_resources(sk.get("resources"), f"skill '{sid}'"))

        if "work_context" in sk and sk.get("work_context") is not None:
            errors.extend(validate_work_context(sk.get("work_context"), f"skill '{sid}'"))

        if "peer_mentorable" in sk and sk.get("peer_mentorable") is not None:
            errors.extend(validate_peer_mentorable(sk.get("peer_mentorable"), f"skill '{sid}'"))

        if "experience_level" in sk and sk.get("experience_level") is not None:
            errors.extend(validate_experience_level(sk.get("experience_level"), f"skill '{sid}'"))

        scale = sk.get("scale")
        if not isinstance(scale, dict):
            errors.append(f"skill '{sid}': missing or invalid 'scale' object.")
        else:
            keys = set(scale.keys())
            if keys != _VALID_SCALE_KEYS:
                missing = sorted(_VALID_SCALE_KEYS - keys)
                extra = sorted(keys - _VALID_SCALE_KEYS)
                errors.append(
                    f"skill '{sid}': scale keys must be exactly ['2.0', '3.0', '4.0'] (missing={missing}, extra={extra})."
                )
            for lvl in sorted(_VALID_SCALE_KEYS & keys):
                lvl_obj = scale.get(lvl)
                if not isinstance(lvl_obj, dict):
                    errors.append(f"skill '{sid}': scale['{lvl}'] must be an object.")
                    continue
                if not isinstance(lvl_obj.get("label"), str) or not lvl_obj["label"].strip():
                    errors.append(f"skill '{sid}': scale['{lvl}'].label must be a non-empty string.")
                criteria = lvl_obj.get("criteria")
                if not isinstance(criteria, list) or len(criteria) == 0:
                    errors.append(
                        f"skill '{sid}': scale['{lvl}'].criteria must be a non-empty list."
                    )
                else:
                    for idx, crit in enumerate(criteria):
                        if not isinstance(crit, str) or not crit.strip():
                            errors.append(
                                f"skill '{sid}': scale['{lvl}'].criteria[{idx}] must be a non-empty string."
                            )

        _validate_rule_schema(
            sk.get("unlock_rules"),
            f"skill '{sid}'",
            domains,
            skills,
            domain_skill_counts,
            errors,
        )

    for q_did, quiz in quizzes.items():
        if not isinstance(quiz, dict):
            errors.append(f"quiz '{q_did}': must be an object.")
            continue
        did = quiz.get("domain_id")
        if not isinstance(did, str) or not did.strip():
            errors.append(f"quiz '{q_did}': missing 'domain_id'.")
        elif did not in domains:
            errors.append(f"quiz '{q_did}': dangling domain_id '{did}'.")
        if not isinstance(quiz.get("title"), str) or not quiz["title"].strip():
            errors.append(f"quiz '{q_did}': missing or empty 'title'.")

        if get_quiz_schema_version(quiz) == 2:
            validate_quiz_v2(
                q_did,
                did,
                quiz,
                domains,
                skills,
                disabled_skills,
                errors,
                allow_partial_coverage=allow_partial_quiz,
            )
            continue

        if strict_v2:
            errors.append(
                f"quiz '{q_did}': legacy v1 quiz schema is not allowed under --strict-v2 (expected schema_version: 2)."
            )

        questions = quiz.get("questions")
        if not isinstance(questions, list) or len(questions) == 0:
            errors.append(f"quiz '{q_did}': 'questions' must be a non-empty list.")
            continue
        for idx, q in enumerate(questions):
            q_label = f"quiz '{q_did}'.questions[{idx}]"
            if not isinstance(q, dict):
                errors.append(f"{q_label}: must be an object.")
                continue
            if not isinstance(q.get("id"), str) or not q["id"].strip():
                errors.append(f"{q_label}: missing or empty 'id'.")
            q_sid = q.get("skill_id")
            if not isinstance(q_sid, str) or not q_sid.strip():
                errors.append(f"{q_label}: missing or empty 'skill_id'.")
            elif q_sid not in skills:
                errors.append(f"{q_label}: dangling skill_id '{q_sid}'.")
            elif isinstance(did, str) and skills[q_sid].get("domain_id") != did:
                errors.append(
                    f"{q_label}: skill_id '{q_sid}' belongs to domain '{skills[q_sid].get('domain_id')}', not '{did}'."
                )
            if not isinstance(q.get("prompt"), str) or not q["prompt"].strip():
                errors.append(f"{q_label}: missing or empty 'prompt'.")
            options = q.get("options")
            if not isinstance(options, list) or len(options) == 0:
                errors.append(f"{q_label}: 'options' must be a non-empty list.")
                continue
            for oidx, opt in enumerate(options):
                o_label = f"{q_label}.options[{oidx}]"
                if not isinstance(opt, dict):
                    errors.append(f"{o_label}: must be an object.")
                    continue
                if not isinstance(opt.get("label"), str) or not opt["label"].strip():
                    errors.append(f"{o_label}: missing or empty 'label'.")
                est = opt.get("estimated_level")
                if not _is_number(est):
                    errors.append(f"{o_label}: 'estimated_level' must be a number (got {est!r}).")
                else:
                    est_f = float(est)
                    if est_f > 3.0:
                        errors.append(
                            f"{o_label}: placement quiz estimated_level {est_f} exceeds maximum 3.0."
                        )
                    elif est_f not in _VALID_QUIZ_LEVELS:
                        errors.append(
                            f"{o_label}: estimated_level {est_f} must be a half-step in 0.0..3.0."
                        )

    for cyc in detect_cycles(catalog):
        errors.append(f"dependency cycle detected: {' -> '.join(cyc)}")

    return errors
