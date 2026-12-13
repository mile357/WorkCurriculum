"""Automated Curriculum Quality, Workplace Method I & Phase 4 Editorial Gate Tests.

Run automatically with `python3 -m unittest discover -s tests` after any curriculum edit
in `packs/` or `builder/` to enforce schema v2 quizzes, 4-lens rubric guardrails,
EPA `work_activity` structure, resource coverage, and zero banned Method I /
Developmental Firewall anti-pattern phrasing.
"""

from __future__ import annotations

import copy
import json
import re
import subprocess
import sys
import unittest
from pathlib import Path
from typing import Any

from lc_engine import graph, packs

ROOT_DIR = Path(__file__).resolve().parent.parent
REAL_PACKS_DIR = ROOT_DIR / "packs"
BUILDER_DIR = ROOT_DIR / "builder"
EXAMPLE_WORKPLACE_PACK_DIR = BUILDER_DIR / "examples" / "incident-response-starter"

# Editorial anti-patterns prohibited by resources/04-review-rubric.md (core legacy + shared)
BANNED_CRITERIA_PATTERNS: list[tuple[re.Pattern[str], str]] = [
    (re.compile(r"\bwithout prompting\b", re.I), "avoid 'without prompting' (Gordon/neurodiversity gate)"),
    (re.compile(r"\bwithout reminders?\b", re.I), "avoid 'without reminders' (executive-function/compliance gate)"),
    (re.compile(r"\bwithout needing reminders?\b", re.I), "avoid 'without needing reminders'"),
    (re.compile(r"\bwithout arguing\b", re.I), "avoid 'without arguing' (Method I compliance framing)"),
    (re.compile(r"\bwithout sulking\b", re.I), "avoid 'without sulking' (shaming/compliance framing)"),
    (
        re.compile(r"(?<!no forced )(?<!zero forced )\beye contact\b", re.I),
        "avoid requiring 'eye contact' (neurotypical conformity gate)",
    ),
    (re.compile(r"\bactual paystubs?\b", re.I), "avoid 'actual paystubs' without mock/allowance equivalent (age equity)"),
]

# Extended Workplace Method I, Neurodiversity, Developmental Firewall & Gamification anti-patterns
WORKPLACE_BANNED_PATTERNS: list[tuple[re.Pattern[str], str]] = [
    # Compliance / nagging / shaming (Gordon L.E.T. Method I)
    (re.compile(r"\bwithout prompting\b", re.I), "avoid 'without prompting' (Method I / neurodiversity gate)"),
    (re.compile(r"\bwithout reminders?\b", re.I), "avoid 'without reminders' (executive-function / compliance gate)"),
    (re.compile(r"\bwithout needing reminders?\b", re.I), "avoid 'without needing reminders' (compliance gate)"),
    (re.compile(r"\bwithout arguing\b", re.I), "avoid 'without arguing' (Method I compliance framing)"),
    (re.compile(r"\bwithout sulking\b", re.I), "avoid 'without sulking' (shaming / compliance framing)"),
    (re.compile(r"\bwithout pushback\b", re.I), "avoid 'without pushback' (Method I compliance framing)"),
    (re.compile(r"\bwithout complaining\b", re.I), "avoid 'without complaining' (affect policing / Method I)"),
    (re.compile(r"\bwithout being told\b", re.I), "avoid 'without being told' (invisible-nagging / Method I)"),
    (re.compile(r"\bcheerfully accepts?\b", re.I), "avoid 'cheerfully accepts' (affect policing / Method I)"),
    (re.compile(r"\bnever questions?\b", re.I), "avoid 'never questions' (obedience / Method I framing)"),
    (re.compile(r"\balways obeys?\b", re.I), "avoid 'always obeys' (obedience / Method I framing)"),
    # Neurotypical conformity traps
    (
        re.compile(r"(?<!no forced )(?<!zero forced )\beye contact\b", re.I),
        "avoid requiring 'eye contact' (neurotypical conformity trap)",
    ),
    (re.compile(r"\bsits still\b", re.I), "avoid requiring 'sits still' (neurotypical conformity trap)"),
    # HR / PIP / Developmental Firewall violations
    (re.compile(r"\bperformance reviews?\b", re.I), "avoid 'performance review' (Developmental Firewall / HR boundary)"),
    (re.compile(r"\bPIP\b"), "avoid 'PIP' (Developmental Firewall / HR boundary)"),
    (
        re.compile(r"\bperformance improvement plans?\b", re.I),
        "avoid 'performance improvement plan' (Developmental Firewall / HR boundary)",
    ),
    (re.compile(r"\bdisciplinary\b", re.I), "avoid 'disciplinary' (Developmental Firewall / HR boundary)"),
    (re.compile(r"\bwritten warnings?\b", re.I), "avoid 'written warning' (Developmental Firewall / HR boundary)"),
    (
        re.compile(r"\bexceeds expectations rating\b", re.I),
        "avoid 'exceeds expectations rating' (Developmental Firewall / HR boundary)",
    ),
    (re.compile(r"\bquotas?\b", re.I), "avoid 'quota' (Goodhart's Law / Developmental Firewall)"),
    (re.compile(r"\bticket velocity\b", re.I), "avoid 'ticket velocity' (Developmental Firewall / task-tracker leak)"),
    (re.compile(r"\bstory points?\b", re.I), "avoid 'story points' (Developmental Firewall / task-tracker leak)"),
    (
        re.compile(r"\bdue dates?\b", re.I),
        "avoid 'due date' (Developmental Firewall — deadlines live outside WorkCurriculum)",
    ),
    (re.compile(r"\boverdue\b", re.I), "avoid 'overdue' (Developmental Firewall — overdue flags are prohibited)"),
    (re.compile(r"\bSLA breach penalt(?:y|ies)\b", re.I), "avoid 'SLA breach penalty' (punitive HR/compliance framing)"),
    # Scalar gamification leakage
    (re.compile(r"\bXP\b"), "avoid 'XP' (scalar points economy is prohibited in WorkCurriculum)"),
    (re.compile(r"\bexperience points?\b", re.I), "avoid 'experience points' (scalar gamification leakage)"),
    (re.compile(r"\bcharacter levels?\b", re.I), "avoid 'character level' (RPG gamification leakage)"),
    (re.compile(r"\bleaderboards?\b", re.I), "avoid 'leaderboard' (comparative ranking / gamification leakage)"),
    (re.compile(r"\brank points?\b", re.I), "avoid 'rank points' (scalar gamification leakage)"),
]

# Unbounded / multi-month 3.0 vehicle anti-patterns on work_activity skills (<= 1-2 week Bounded-Vehicle Rule)
UNBOUNDED_3_0_VEHICLE_PATTERNS: list[tuple[re.Pattern[str], str]] = [
    (re.compile(r"\bfor 6 months\b", re.I), "violates <= 1-2 week Bounded-Vehicle Rule ('for 6 months')"),
    (re.compile(r"\bover a full year\b", re.I), "violates <= 1-2 week Bounded-Vehicle Rule ('over a full year')"),
    (re.compile(r"\bfor 12 months\b", re.I), "violates <= 1-2 week Bounded-Vehicle Rule ('for 12 months')"),
    (
        re.compile(r"\bevery quarter for a year\b", re.I),
        "violates <= 1-2 week Bounded-Vehicle Rule ('every quarter for a year')",
    ),
    (re.compile(r"\bfor (?:a|1) month\b", re.I), "violates <= 1-2 week Bounded-Vehicle Rule ('for 1 month')"),
    (re.compile(r"\bfor (?:a|1) quarter\b", re.I), "violates <= 1-2 week Bounded-Vehicle Rule ('for a quarter')"),
    (
        re.compile(r"\bfor (?:[3-9]|[1-9]\d+) weeks\b", re.I),
        "violates <= 1-2 week Bounded-Vehicle Rule (multi-week 3.0 window)",
    ),
    (
        re.compile(r"\bfor (?:[2-9]|1\d+) months\b", re.I),
        "violates <= 1-2 week Bounded-Vehicle Rule (multi-month 3.0 window)",
    ),
    (re.compile(r"\bat all times\b", re.I), "violates Bounded-Vehicle Rule (unbounded 'at all times')"),
    (re.compile(r"\b100%\s+of the time\b", re.I), "violates Bounded-Vehicle Rule (unbounded '100% of the time')"),
]

TICKET_ID_RE = re.compile(
    r"\b(?:JIRA|TICKET|INC|CHG|PRB|REQ|SNOW|LIN|TASK|BUG|STORY|EPIC|ISSUE)-\d+\b"
)
WORK_CONTEXT_DUE_DATE_RE = re.compile(
    r"(?:\bdue\s+(?:date|by\b|\d{4}-\d{2}-\d{2})|\bdeadline\s*:|\boverdue\b|\bby\s+\d{4}-\d{2}-\d{2}\b)",
    re.I,
)

VALID_WORKPLACE_SKILL_TYPES = {"capability", "work_activity", "habit"}
VALID_WORKPLACE_EXPERIENCE_LEVELS = {"foundational", "practitioner", "senior", "all-levels"}
VALID_LEGACY_AGE_BANDS = {"8-12", "12-18", "all-ages"}
VALID_WORKPLACE_RESOURCE_TYPES = {
    "book",
    "video",
    "guide",
    "interactive",
    "runbook",
    "sandbox",
    "internal",
}


def lint_workplace_catalog(
    catalog: dict[str, Any],
    *,
    require_workplace_fields: bool = True,
) -> list[str]:
    """Lint a catalog dict against WorkCurriculum Method I, Developmental Firewall, and EPA rules.

    Returns a list of human-readable issue strings (empty list means clean pass).
    """
    issues: list[str] = []
    packs = catalog.get("packs") or {}
    domains = catalog.get("domains") or {}
    skills = catalog.get("skills") or {}
    quizzes = catalog.get("quizzes") or {}

    def _scan_banned(text: str, location: str) -> None:
        for pat, reason in WORKPLACE_BANNED_PATTERNS:
            if pat.search(text):
                issues.append(f"{location}: {reason} -> {text!r}")

    def _scan_due_date(text: str, location: str) -> None:
        if WORK_CONTEXT_DUE_DATE_RE.search(text):
            issues.append(f"{location}: hardcoded due date/deadline prohibited -> {text!r}")

    for pid, pack in sorted(packs.items()):
        if not isinstance(pack, dict):
            continue
        for field in ("name", "description", "tree_name", "tree_description", "ring_horizon_label"):
            val = str(pack.get(field) or "")
            if val:
                _scan_banned(val, f"pack '{pid}'.{field}")
        rt = pack.get("ring_titles")
        if isinstance(rt, dict):
            for rk, rv in rt.items():
                if isinstance(rv, str) and rv.strip():
                    _scan_banned(rv, f"pack '{pid}'.ring_titles[{rk!r}]")

    for did, dom in sorted(domains.items()):
        if not isinstance(dom, dict):
            continue
        for field in ("name", "description"):
            val = str(dom.get(field) or "")
            if val:
                _scan_banned(val, f"domain '{did}'.{field}")
                _scan_due_date(val, f"domain '{did}'.{field}")

    for sid, sk in sorted(skills.items()):
        if not isinstance(sk, dict):
            continue

        for field in ("name", "summary"):
            val = str(sk.get(field) or "")
            if val:
                _scan_banned(val, f"skill '{sid}'.{field}")
                _scan_due_date(val, f"skill '{sid}'.{field}")

        stype = sk.get("skill_type", "capability")
        if stype not in VALID_WORKPLACE_SKILL_TYPES:
            issues.append(
                f"skill '{sid}': invalid skill_type {stype!r} "
                f"(expected one of {sorted(VALID_WORKPLACE_SKILL_TYPES)})"
            )

        # Individual skills (ind-*) MUST set peer_mentorable: false
        if str(sid).startswith("ind-"):
            if sk.get("peer_mentorable") is not False:
                issues.append(
                    f"skill '{sid}': individual-track 'ind-*' skill must set 'peer_mentorable': false"
                )

        # EPA work_activity structural checks
        work_context = sk.get("work_context")
        if stype == "work_activity":
            if not isinstance(work_context, list) or len(work_context) == 0:
                issues.append(
                    f"skill '{sid}': work_activity skill must include a non-empty 'work_context' list"
                )
        if work_context is not None:
            if not isinstance(work_context, list):
                issues.append(f"skill '{sid}': 'work_context' must be a list of strings")
            else:
                for idx, ctx in enumerate(work_context):
                    if not isinstance(ctx, str) or not ctx.strip():
                        issues.append(f"skill '{sid}'.work_context[{idx}]: must be a non-empty string")
                        continue
                    _scan_banned(ctx, f"skill '{sid}'.work_context[{idx}]")
                    if TICKET_ID_RE.search(ctx):
                        issues.append(
                            f"skill '{sid}'.work_context[{idx}]: hardcoded ticket ID prohibited -> {ctx!r}"
                        )
                    if WORK_CONTEXT_DUE_DATE_RE.search(ctx):
                        issues.append(
                            f"skill '{sid}'.work_context[{idx}]: hardcoded due date/deadline prohibited -> {ctx!r}"
                        )

        scale = sk.get("scale") or {}
        if isinstance(scale, dict):
            for lvl in ("2.0", "3.0", "4.0"):
                tier = scale.get(lvl) or {}
                if not isinstance(tier, dict):
                    continue
                lbl = str(tier.get("label") or "")
                if lbl:
                    _scan_banned(lbl, f"skill '{sid}'.scale['{lvl}'].label")
                for idx, crit in enumerate(tier.get("criteria") or []):
                    txt = str(crit or "")
                    _scan_banned(txt, f"skill '{sid}'.scale['{lvl}'].criteria[{idx}]")
                    _scan_due_date(txt, f"skill '{sid}'.scale['{lvl}'].criteria[{idx}]")
                    if TICKET_ID_RE.search(txt):
                        issues.append(
                            f"skill '{sid}'.scale['{lvl}'].criteria[{idx}]: hardcoded ticket ID prohibited -> {txt!r}"
                        )
                    if lvl == "3.0":
                        for pat, reason in UNBOUNDED_3_0_VEHICLE_PATTERNS:
                            if pat.search(txt):
                                issues.append(
                                    f"skill '{sid}'.scale['3.0'].criteria[{idx}]: {reason} -> {txt!r}"
                                )

            if require_workplace_fields:
                t4_label = str((scale.get("4.0") or {}).get("label") or "").lower()
                if (
                    "complete at least one" not in t4_label
                    and "voluntary" not in t4_label
                    and "optional" not in t4_label
                ):
                    issues.append(
                        f"skill '{sid}': scale['4.0'].label should clarify voluntary / 'Complete at least one' "
                        f"(got {t4_label!r})"
                    )

        if require_workplace_fields:
            exp_lvl = sk.get("experience_level")
            if exp_lvl is not None and exp_lvl not in VALID_WORKPLACE_EXPERIENCE_LEVELS:
                issues.append(
                    f"skill '{sid}': invalid experience_level {exp_lvl!r} "
                    f"(allowed: {sorted(VALID_WORKPLACE_EXPERIENCE_LEVELS)})"
                )
            for ridx, res in enumerate(sk.get("resources") or []):
                if not isinstance(res, dict):
                    issues.append(f"skill '{sid}'.resources[{ridx}]: must be an object")
                    continue
                for rfield in ("title", "notes"):
                    rval = str(res.get(rfield) or "")
                    if rval:
                        _scan_banned(rval, f"skill '{sid}'.resources[{ridx}].{rfield}")
                rtype = res.get("type")
                if rtype not in VALID_WORKPLACE_RESOURCE_TYPES:
                    issues.append(
                        f"skill '{sid}'.resources[{ridx}]: invalid resource type {rtype!r} "
                        f"(allowed: {sorted(VALID_WORKPLACE_RESOURCE_TYPES)})"
                    )
                res_exp = res.get("experience_level")
                res_age = res.get("age_band")
                if res_exp is not None:
                    if res_exp not in VALID_WORKPLACE_EXPERIENCE_LEVELS:
                        issues.append(
                            f"skill '{sid}'.resources[{ridx}]: invalid experience_level {res_exp!r}"
                        )
                elif res_age is not None:
                    if res_age not in VALID_LEGACY_AGE_BANDS:
                        issues.append(
                            f"skill '{sid}'.resources[{ridx}]: invalid age_band {res_age!r}"
                        )
                else:
                    issues.append(
                        f"skill '{sid}'.resources[{ridx}]: must include valid 'experience_level' (or 'age_band')"
                    )

    for q_did, quiz in sorted(quizzes.items()):
        if not isinstance(quiz, dict):
            continue
        for field in ("title", "description"):
            val = str(quiz.get(field) or "")
            if val:
                _scan_banned(val, f"quiz '{q_did}'.{field}")
        for sidx, sc in enumerate(quiz.get("skill_checks") or []):
            if not isinstance(sc, dict):
                continue
            for qidx, q in enumerate(sc.get("questions") or []):
                if not isinstance(q, dict):
                    continue
                for field in ("prompt", "explanation"):
                    val = str(q.get(field) or "")
                    if val:
                        _scan_banned(val, f"quiz '{q_did}'.skill_checks[{sidx}].questions[{qidx}].{field}")
                for oidx, opt in enumerate(q.get("options") or []):
                    if isinstance(opt, dict):
                        olbl = str(opt.get("label") or "")
                        if olbl:
                            _scan_banned(
                                olbl,
                                f"quiz '{q_did}'.skill_checks[{sidx}].questions[{qidx}].options[{oidx}].label",
                            )

    return issues


def _load_single_pack_json_catalog(pack_dir: Path) -> dict[str, Any]:
    """Load a standalone pack folder directly from JSON files for linting tests."""
    pack_raw = json.loads((pack_dir / "pack.json").read_text(encoding="utf-8"))
    pack_id = str(pack_raw["id"])
    domains: dict[str, dict[str, Any]] = {}
    skills: dict[str, dict[str, Any]] = {}
    quizzes: dict[str, dict[str, Any]] = {}

    domains_dir = pack_dir / "domains"
    if domains_dir.is_dir():
        for ddir in sorted(domains_dir.iterdir()):
            if not ddir.is_dir():
                continue
            dfile = ddir / "domain.json"
            if dfile.is_file():
                d_raw = json.loads(dfile.read_text(encoding="utf-8"))
                domains[str(d_raw["id"])] = d_raw
            qfile = ddir / "quiz.json"
            if qfile.is_file():
                q_raw = json.loads(qfile.read_text(encoding="utf-8"))
                quizzes[str(q_raw["domain_id"])] = q_raw
            sdir = ddir / "skills"
            if sdir.is_dir():
                for sfile in sorted(sdir.glob("*.json")):
                    s_raw = json.loads(sfile.read_text(encoding="utf-8"))
                    skills[str(s_raw["id"])] = s_raw

    return {
        "packs": {pack_id: pack_raw},
        "domains": domains,
        "skills": skills,
        "quizzes": quizzes,
    }


class TestCurriculumQualityGates(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.catalog = packs.load_catalog(None, packs_dir=REAL_PACKS_DIR, include_disabled=True)

    def test_strict_v2_schema_and_dag_validation(self) -> None:
        errors = graph.validate_catalog(self.catalog, strict_v2=True)
        self.assertEqual(
            errors,
            [],
            "Curriculum failed strict v2 validation:\n" + "\n".join(errors),
        )
        self.assertEqual(
            self.catalog.get("warnings", []),
            [],
            f"Unexpected pack load warnings: {self.catalog.get('warnings')}",
        )

    def test_all_domains_have_v2_quizzes_covering_every_skill(self) -> None:
        domains = self.catalog["domains"]
        quizzes = self.catalog["quizzes"]
        skills = self.catalog["skills"]

        for did in domains:
            self.assertIn(did, quizzes, f"Domain '{did}' is missing quiz.json")
            quiz = quizzes[did]
            self.assertEqual(
                graph.get_quiz_schema_version(quiz),
                2,
                f"Domain '{did}' quiz.json must use schema_version: 2",
            )
            self.assertLessEqual(float(quiz.get("max_level", 2.0)), 2.0)

            covered = graph.get_quiz_covered_skill_ids(quiz)
            domain_skill_ids = {sid for sid, sk in skills.items() if sk.get("domain_id") == did}
            missing = sorted(domain_skill_ids - covered)
            self.assertEqual(
                missing,
                [],
                f"Domain '{did}' quiz.json does not cover all skills: {missing}",
            )

    def test_all_skills_meet_phase4_rubric_and_resource_gates(self) -> None:
        issues = []
        for sid, sk in sorted(self.catalog["skills"].items()):
            # 1. Explicit skill_type
            stype = sk.get("skill_type")
            if stype not in ("capability", "work_activity", "habit"):
                issues.append(f"{sid}: invalid or missing skill_type ({stype!r})")

            # 2. Verified resources present
            res_list = sk.get("resources")
            if not isinstance(res_list, list) or len(res_list) < 1:
                issues.append(f"{sid}: must include at least 1 verified resource")

            # 3. Consistent 2.0 label and 4.0 tier must clarify "Complete at least one"
            scale = sk.get("scale") or {}
            t2_label = str((scale.get("2.0") or {}).get("label") or "")
            if t2_label != "Foundational Knowledge":
                issues.append(f"{sid}: scale['2.0'].label should be 'Foundational Knowledge' (got {t2_label!r})")
            t4 = scale.get("4.0") or {}
            t4_label = str(t4.get("label") or "")
            if "complete at least one" not in t4_label.lower():
                issues.append(f"{sid}: scale['4.0'].label should include '(Complete at least one)' (got {t4_label!r})")

            # 4. Zero banned anti-pattern phrases across 2.0 / 3.0 / 4.0 criteria
            for lvl in ("2.0", "3.0", "4.0"):
                criteria = (scale.get(lvl) or {}).get("criteria") or []
                for idx, line in enumerate(criteria):
                    txt = str(line or "")
                    for pat, reason in BANNED_CRITERIA_PATTERNS:
                        if pat.search(txt):
                            issues.append(f"{sid} scale[{lvl}][{idx}]: {reason} -> {txt!r}")

        self.assertEqual(
            issues,
            [],
            "Curriculum Phase 4 quality gate failures:\n" + "\n".join(issues),
        )

    def test_quiz_options_have_no_severe_length_bias(self) -> None:
        """Prevent 'pick the longest option' gaming on Level 2.0 placement checks."""
        biased = []
        for did, quiz in sorted(self.catalog["quizzes"].items()):
            for sc in quiz.get("skill_checks") or []:
                for item in sc.get("questions") or []:
                    non_unsure = [o for o in (item.get("options") or []) if not o.get("is_unsure")]
                    correct_opts = [o for o in non_unsure if o.get("correct")]
                    wrong_opts = [o for o in non_unsure if not o.get("correct")]
                    if not correct_opts or not wrong_opts:
                        continue
                    corr_len = len(str(correct_opts[0].get("label") or ""))
                    max_wrong = max(len(str(o.get("label") or "")) for o in wrong_opts)
                    if corr_len > max_wrong * 1.65 and (corr_len - max_wrong) >= 25:
                        biased.append(
                            f"{did}/{item.get('id')}: correct={corr_len} chars vs max_wrong={max_wrong} chars"
                        )
        self.assertEqual(
            biased,
            [],
            "Severe quiz option-length bias detected:\n" + "\n".join(biased),
        )

    def test_no_fractional_unlock_thresholds(self) -> None:
        """All unlock_rules min_level thresholds must be whole numbers (e.g. 2.0 or 3.0)."""
        fractional = []

        def walk(rule, owner: str) -> None:
            if isinstance(rule, dict):
                if "min_level" in rule:
                    ml = float(rule["min_level"])
                    if ml != int(ml):
                        fractional.append(f"{owner}: fractional min_level={ml} in {rule}")
                for v in rule.values():
                    walk(v, owner)
            elif isinstance(rule, list):
                for v in rule:
                    walk(v, owner)

        for did, dom in sorted(self.catalog["domains"].items()):
            walk(dom.get("unlock_rules"), f"domain:{did}")
        for sid, sk in sorted(self.catalog["skills"].items()):
            walk(sk.get("unlock_rules"), f"skill:{sid}")

        self.assertEqual(
            fractional,
            [],
            "Fractional unlock_rules min_level thresholds detected:\n" + "\n".join(fractional),
        )

    def test_all_book_resources_have_valid_isbn13(self) -> None:
        """Every book resource must include a check-digit-valid ISBN-13."""
        bad = []
        for sid, sk in sorted(self.catalog["skills"].items()):
            for res in sk.get("resources") or []:
                if res.get("type") != "book":
                    continue
                isbn = str(res.get("isbn") or "").strip()
                digits = [int(c) for c in isbn if c.isdigit()]
                if len(digits) != 13:
                    bad.append(f"{sid}: book {res.get('title')!r} missing/invalid ISBN-13 ({isbn!r})")
                    continue
                total = sum(d * (1 if i % 2 == 0 else 3) for i, d in enumerate(digits[:12]))
                if (10 - (total % 10)) % 10 != digits[12]:
                    bad.append(f"{sid}: book {res.get('title')!r} failed ISBN-13 check digit ({isbn!r})")
        self.assertEqual(
            bad,
            [],
            "Invalid or missing book ISBN-13 entries:\n" + "\n".join(bad),
        )


class TestWorkplaceMethodILinter(unittest.TestCase):
    def setUp(self) -> None:
        self.clean_catalog = _load_single_pack_json_catalog(EXAMPLE_WORKPLACE_PACK_DIR)

    def test_builder_incident_response_starter_passes_linter_and_strict_validator(self) -> None:
        lint_issues = lint_workplace_catalog(self.clean_catalog, require_workplace_fields=True)
        self.assertEqual(
            lint_issues,
            [],
            "Starter example pack failed lint_workplace_catalog:\n" + "\n".join(lint_issues),
        )

        # Also verify against WorkCurriculum's live engine loader & strict v2 validator
        engine_catalog = packs.load_catalog(
            None, packs_dir=EXAMPLE_WORKPLACE_PACK_DIR.parent, include_disabled=True
        )
        engine_errors = graph.validate_catalog(engine_catalog, strict_v2=True)
        self.assertEqual(
            engine_errors,
            [],
            "Starter example pack failed lc_engine.graph.validate_catalog(strict_v2=True):\n"
            + "\n".join(engine_errors),
        )

        proc = subprocess.run(
            [sys.executable, str(BUILDER_DIR / "validate.py"), str(EXAMPLE_WORKPLACE_PACK_DIR), "--strict"],
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(
            proc.returncode,
            0,
            f"builder/validate.py --strict failed:\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}",
        )

    def test_linter_catches_compliance_and_neurotypical_conformity_phrases(self) -> None:
        cat = copy.deepcopy(self.clean_catalog)
        cat["skills"]["incident-triage.severity-classification"]["scale"]["3.0"]["criteria"] = [
            "Executes alerts without prompting, without reminders, and without being told.",
            "Cheerfully accepts escalations without pushback, without complaining, and without arguing.",
            "Never questions policy, always obeys, without sulking, sits still, and holds eye contact.",
        ]
        issues = lint_workplace_catalog(cat, require_workplace_fields=True)
        joined = "\n".join(issues)
        for expected in (
            "without prompting",
            "without reminders",
            "without being told",
            "cheerfully accepts",
            "without pushback",
            "without complaining",
            "without arguing",
            "never questions",
            "always obeys",
            "without sulking",
            "sits still",
            "eye contact",
        ):
            self.assertIn(expected, joined, f"Expected linter to flag {expected!r}")

        # Negative check: 'no forced eye contact' is explicitly permitted
        cat_ok = copy.deepcopy(self.clean_catalog)
        cat_ok["skills"]["incident-triage.severity-classification"]["scale"]["3.0"]["criteria"][0] = (
            "Listens attentively during triage handoffs (with no forced eye contact required)."
        )
        self.assertEqual(lint_workplace_catalog(cat_ok, require_workplace_fields=True), [])

    def test_linter_catches_hr_pip_and_developmental_firewall_violations(self) -> None:
        cat = copy.deepcopy(self.clean_catalog)
        cat["skills"]["incident-triage.severity-classification"]["scale"]["3.0"]["criteria"] = [
            "Achieves an exceeds expectations rating in annual performance review to avoid a PIP or performance improvement plan.",
            "Meets ticket velocity quota and story points with zero overdue due dates, written warning, disciplinary action, or SLA breach penalty.",
        ]
        issues = lint_workplace_catalog(cat, require_workplace_fields=True)
        joined = "\n".join(issues)
        for expected in (
            "performance review",
            "PIP",
            "performance improvement plan",
            "exceeds expectations rating",
            "ticket velocity",
            "quota",
            "story points",
            "overdue",
            "due date",
            "written warning",
            "disciplinary",
            "SLA breach penalty",
        ):
            self.assertIn(expected, joined, f"Expected linter to flag {expected!r}")

    def test_linter_catches_scalar_gamification_leakage(self) -> None:
        cat = copy.deepcopy(self.clean_catalog)
        cat["domains"]["incident-triage"]["description"] = (
            "Earn 150 XP and experience points to raise your character level and rank points on the team leaderboard."
        )
        issues = lint_workplace_catalog(cat, require_workplace_fields=True)
        joined = "\n".join(issues)
        for expected in ("XP", "experience points", "character level", "rank points", "leaderboard"):
            self.assertIn(expected, joined, f"Expected linter to flag {expected!r}")

    def test_linter_catches_unbounded_3_0_vehicles_on_work_activity(self) -> None:
        phrases = [
            "Runs on-call triage for 6 months cleanly.",
            "Maintains triage quality over a full year.",
            "Handles escalations for 12 months without errors.",
            "Facilitates reviews every quarter for a year.",
            "Follows the runbook at all times.",
            "Posts status updates 100% of the time.",
        ]
        for phrase in phrases:
            cat = copy.deepcopy(self.clean_catalog)
            cat["skills"]["incident-triage.initial-alert-triage"]["scale"]["3.0"]["criteria"][0] = phrase
            issues = lint_workplace_catalog(cat, require_workplace_fields=True)
            self.assertTrue(
                any("Bounded-Vehicle" in i for i in issues),
                f"Expected Bounded-Vehicle failure for {phrase!r}, got {issues}",
            )

    def test_linter_catches_epa_structural_and_individual_skill_violations(self) -> None:
        # Missing work_context on work_activity
        cat = copy.deepcopy(self.clean_catalog)
        cat["skills"]["incident-triage.initial-alert-triage"]["work_context"] = []
        issues = lint_workplace_catalog(cat, require_workplace_fields=True)
        self.assertTrue(any("work_context" in i for i in issues), issues)

        # Hardcoded Jira ticket ID & due date in work_context
        cat = copy.deepcopy(self.clean_catalog)
        cat["skills"]["incident-triage.initial-alert-triage"]["work_context"] = [
            "Close JIRA-123 due by Friday"
        ]
        issues = lint_workplace_catalog(cat, require_workplace_fields=True)
        self.assertTrue(any("ticket ID" in i for i in issues), issues)
        self.assertTrue(any("due date" in i.lower() for i in issues), issues)

        # ind-* skill with peer_mentorable: true
        cat = copy.deepcopy(self.clean_catalog)
        ind_sk = copy.deepcopy(cat["skills"]["incident-triage.severity-classification"])
        ind_sk["id"] = "ind-incident-triage.bespoke-drill"
        ind_sk["peer_mentorable"] = True
        cat["skills"]["ind-incident-triage.bespoke-drill"] = ind_sk
        issues = lint_workplace_catalog(cat, require_workplace_fields=True)
        self.assertTrue(any("peer_mentorable" in i for i in issues), issues)

        # Missing voluntary / Complete at least one on 4.0 label
        cat = copy.deepcopy(self.clean_catalog)
        cat["skills"]["incident-triage.severity-classification"]["scale"]["4.0"]["label"] = "Mastery Tier"
        issues = lint_workplace_catalog(cat, require_workplace_fields=True)
        self.assertTrue(any("scale['4.0'].label" in i for i in issues), issues)


if __name__ == "__main__":
    unittest.main()
