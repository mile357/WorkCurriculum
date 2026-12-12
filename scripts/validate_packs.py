#!/usr/bin/env python3
"""CLI validator for LifeCurriculum pack manifests, domains, skills, quizzes, and unlock DAG."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from lc_engine.graph import (
    evaluate_learner_graph,
    get_quiz_covered_skill_ids,
    get_quiz_schema_version,
    is_empty_unlock_rule,
    validate_catalog,
)
from lc_engine.packs import get_packs_dir, load_catalog


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Validate all LifeCurriculum packs, skills, quizzes, and unlock DAG."
    )
    parser.add_argument(
        "--packs-dir",
        type=Path,
        default=None,
        help="Optional packs directory (defaults to LC_PACKS_DIR or ./packs).",
    )
    parser.add_argument(
        "--strict-v2",
        action="store_true",
        help="Fail validation if any domain quiz still uses legacy v1 schema instead of schema_version: 2.",
    )
    parser.add_argument(
        "--allow-partial-quiz",
        action="store_true",
        help="Allow v2 quizzes to cover a non-empty subset of enabled skills in a domain.",
    )
    args = parser.parse_args(argv)

    packs_dir = get_packs_dir(args.packs_dir)
    if not packs_dir.is_dir():
        print(f"ERROR: Packs directory does not exist: {packs_dir}", file=sys.stderr)
        return 1

    try:
        catalog = load_catalog(None, packs_dir=packs_dir, include_disabled=True)
    except (json.JSONDecodeError, OSError, ValueError) as exc:
        print(f"ERROR: Failed to load packs from {packs_dir}: {exc}", file=sys.stderr)
        return 1

    packs = catalog["packs"]
    domains = catalog["domains"]
    skills = catalog["skills"]
    quizzes = catalog["quizzes"]

    errors = validate_catalog(
        catalog,
        strict_v2=args.strict_v2,
        allow_partial_quiz=args.allow_partial_quiz,
    )
    if not packs:
        errors.append(f"No curriculum packs found in {packs_dir}.")

    ring_counts: dict[int, int] = {}
    for dom in domains.values():
        r = dom.get("ring")
        if isinstance(r, int) and not isinstance(r, bool) and r >= 1:
            ring_counts[r] = ring_counts.get(r, 0) + 1

    ring1_domains = {did for did, dom in domains.items() if dom.get("ring") == 1}
    ring1_root_skills = sorted(
        sid
        for sid, sk in skills.items()
        if sk.get("domain_id") in ring1_domains and is_empty_unlock_rule(sk.get("unlock_rules"))
    )

    quiz_skill_ids: set[str] = set()
    v2_quiz_count = 0
    v1_quiz_count = 0
    for quiz in quizzes.values():
        sv = get_quiz_schema_version(quiz)
        if sv == 2:
            v2_quiz_count += 1
        elif sv == 1:
            v1_quiz_count += 1
        quiz_skill_ids.update(get_quiz_covered_skill_ids(quiz))

    # Also verify Day-1 evaluation runs cleanly
    day1_eval = evaluate_learner_graph(catalog, {})

    skill_type_counts: dict[str, int] = {"capability": 0, "work_activity": 0, "habit": 0}
    for sk in skills.values():
        st = str(sk.get("skill_type") or "capability")
        skill_type_counts[st] = skill_type_counts.get(st, 0) + 1

    print("WorkCurriculum Pack Validation Report")
    print("=====================================")
    print(f"Packs directory : {packs_dir}")
    print(
        f"Packs ({len(packs)})      : "
        + (", ".join(f"{p['id']}@{p.get('version', '?')}" for p in packs.values()) or "none")
    )
    ring_summary = ", ".join(
        f"Ring {r}={ring_counts[r]}" for r in sorted(ring_counts)
    ) or "none"
    print(f"Domains ({len(domains)})    : {ring_summary}")
    print(
        f"Skills ({len(skills)})     : "
        f"capability={skill_type_counts.get('capability', 0)}, "
        f"work_activity={skill_type_counts.get('work_activity', 0)}, "
        f"habit={skill_type_counts.get('habit', 0)}"
    )
    print(
        f"Ring 1 roots    : {len(ring1_root_skills)} Day-1 unlocked root skills"
        + (f" ({len(day1_eval['unlocked_skills'])} total Day-1 unlocked)" if skills else "")
    )
    print(
        f"Quiz coverage   : {len(quizzes)}/{len(domains)} domains with quiz.json "
        f"(v2={v2_quiz_count}, v1={v1_quiz_count}), "
        f"{len(quiz_skill_ids)}/{len(skills)} skills covered"
    )

    if errors:
        print(f"\nValidation FAILED ({len(errors)} error(s)):")
        for idx, err in enumerate(errors, start=1):
            print(f"  {idx}. {err}")
        return 1

    print("\nValidation PASSED: 0 errors.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
