#!/usr/bin/env python3
"""Standalone WorkCurriculum Pack Validator & Workplace Method I Linter.

Zero dependencies outside the Python 3 standard library. Safe to copy directly
into the standalone `mile357/WorkCurriculumBuilder` template repository.

Usage:
    python3 validate.py <pack_dir> [--strict] [--json] [--internal-hosts host1,host2]
"""

from __future__ import annotations

import argparse
import json
import math
import os
import re
import sys
import urllib.parse
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any, Optional

# ---------------------------------------------------------------------------
# Schema & Security Constants
# ---------------------------------------------------------------------------

VALID_SCALE_KEYS = {"2.0", "3.0", "4.0"}
VALID_HALF_STEPS = {0.5, 1.0, 1.5, 2.0, 2.5, 3.0, 3.5, 4.0}
VALID_QUIZ_V2_MAX_LEVELS = {0.5, 1.0, 1.5, 2.0}
VALID_SKILL_TYPES = {"capability", "work_activity", "habit"}
VALID_EXPERIENCE_LEVELS = {"foundational", "practitioner", "senior", "all-levels"}
VALID_AGE_BANDS = {"8-12", "12-18", "all-ages"}
VALID_RESOURCE_TYPES = {"book", "video", "guide", "interactive", "runbook", "sandbox", "internal"}
URL_OPTIONAL_RESOURCE_TYPES = {"book", "runbook", "sandbox", "internal"}
URL_REQUIRED_RESOURCE_TYPES = {"video", "guide", "interactive"}
INTERNAL_HOST_CHECK_RESOURCE_TYPES = {"internal", "runbook", "sandbox"}
VALID_RESOURCE_LEVELS = {"2.0", "3.0", "4.0"}
MIN_RING = 1
MAX_RING = 20
MAX_RULE_DEPTH = 32

MAX_ICON_FILE_BYTES = 64 * 1024
MAX_ICON_SHAPES = 64
MAX_SVG_GROUP_DEPTH = 32
_CONTROL_CHARS_RE = re.compile(r"[\x00-\x1f\x7f]")
_ICON_NAME_RE = re.compile(r"^[a-z0-9][a-z0-9._-]{0,127}$")
_SAFE_PATH_D_RE = re.compile(r"^[0-9eE.+\-,\sMmLlHhVvCcSsQqTtAaZz]+$")
_SAFE_POINTS_RE = re.compile(r"^[0-9eE.+\-,\s]+$")
_FORBIDDEN_XML_RE = re.compile(r"<!\s*(DOCTYPE|ENTITY)\b", re.IGNORECASE)
_ALLOWED_SVG_PRIMITIVES = {
    "path",
    "circle",
    "ellipse",
    "rect",
    "line",
    "polyline",
    "polygon",
}
_IGNORED_SVG_METADATA_TAGS = {"title", "desc", "metadata", "defs"}
_FORBIDDEN_SVG_TAGS = {
    "script",
    "foreignobject",
    "iframe",
    "object",
    "embed",
    "image",
    "use",
    "style",
    "a",
    "animate",
    "set",
    "handler",
}

# ---------------------------------------------------------------------------
# Workplace Method I / Developmental Firewall Linter Patterns
# ---------------------------------------------------------------------------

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
    (re.compile(r"\bdue dates?\b", re.I), "avoid 'due date' (Developmental Firewall — deadlines live outside WorkCurriculum)"),
    (re.compile(r"\boverdue\b", re.I), "avoid 'overdue' (Developmental Firewall — overdue flags are prohibited)"),
    (re.compile(r"\bSLA breach penalt(?:y|ies)\b", re.I), "avoid 'SLA breach penalty' (punitive HR/compliance framing)"),
    # Scalar gamification leakage
    (re.compile(r"\bXP\b"), "avoid 'XP' (scalar points economy is prohibited in WorkCurriculum)"),
    (re.compile(r"\bexperience points?\b", re.I), "avoid 'experience points' (scalar gamification leakage)"),
    (re.compile(r"\bcharacter levels?\b", re.I), "avoid 'character level' (RPG gamification leakage)"),
    (re.compile(r"\bleaderboards?\b", re.I), "avoid 'leaderboard' (comparative ranking / gamification leakage)"),
    (re.compile(r"\brank points?\b", re.I), "avoid 'rank points' (scalar gamification leakage)"),
]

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
    (re.compile(r"\bfor (?:[3-9]|[1-9]\d+) weeks\b", re.I), "violates <= 1-2 week Bounded-Vehicle Rule (multi-week 3.0 window)"),
    (re.compile(r"\bfor (?:[2-9]|1\d+) months\b", re.I), "violates <= 1-2 week Bounded-Vehicle Rule (multi-month 3.0 window)"),
    (re.compile(r"\bat all times\b", re.I), "violates Bounded-Vehicle Rule (unbounded 'at all times')"),
    (re.compile(r"\b100%\s+of the time\b", re.I), "violates Bounded-Vehicle Rule (unbounded '100% of the time')"),
]

PACK_ID_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,63}$")
DOMAIN_ID_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,63}$")
SKILL_ID_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,63}\.[a-z0-9][a-z0-9_-]{0,63}$")
MAX_IMPORT_DOMAINS = 200
MAX_IMPORT_SKILLS = 1000
MAX_IMPORT_QUIZZES = 200
MAX_IMPORT_ICONS = 200

TICKET_ID_RE = re.compile(
    r"\b(?:JIRA|TICKET|INC|CHG|PRB|REQ|SNOW|LIN|TASK|BUG|STORY|EPIC|ISSUE)-\d+\b"
)
WORK_CONTEXT_DUE_DATE_RE = re.compile(
    r"(?:\bdue\s+(?:date|by\b|\d{4}-\d{2}-\d{2})|\bdeadline\s*:|\boverdue\b|\bby\s+\d{4}-\d{2}-\d{2}\b)",
    re.I,
)


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _is_number(val: Any) -> bool:
    return isinstance(val, (int, float)) and not isinstance(val, bool)


def _is_valid_ring(val: Any) -> bool:
    return isinstance(val, int) and not isinstance(val, bool) and MIN_RING <= val <= MAX_RING


def is_empty_unlock_rule(rule: Any) -> bool:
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


def _is_valid_isbn13(isbn: str) -> bool:
    digits = [int(c) for c in isbn if c.isdigit()]
    if len(digits) != 13:
        return False
    total = sum(d * (1 if i % 2 == 0 else 3) for i, d in enumerate(digits[:12]))
    return (10 - (total % 10)) % 10 == digits[12]


def _parse_internal_hosts(raw_hosts: Optional[str]) -> set[str]:
    if not raw_hosts:
        return set()
    return {h.strip().lower() for h in raw_hosts.split(",") if h.strip()}


def _host_allowed(hostname: str, allowed_hosts: set[str]) -> bool:
    host = hostname.strip().lower().rstrip(".")
    if not host:
        return False
    for raw_entry in allowed_hosts:
        entry = raw_entry.strip().lower().rstrip(".")
        if not entry:
            continue
        if entry.startswith("*."):
            suffix = entry[1:]
            if len(suffix) > 1 and host.endswith(suffix) and len(host) > len(suffix):
                return True
        elif host == entry:
            return True
    return False


# ---------------------------------------------------------------------------
# SVG Safety Validator (Mirrors WorkCurriculum Icon Sanitizer)
# ---------------------------------------------------------------------------

def _local_tag(tag: str) -> str:
    if not isinstance(tag, str):
        return ""
    if "}" in tag:
        return tag.rsplit("}", 1)[-1].lower()
    return tag.lower()


def _parse_float(raw: Any) -> Optional[float]:
    if raw is None:
        return None
    s = str(raw).strip()
    if not s:
        return None
    if s.endswith("px"):
        s = s[:-2].strip()
    try:
        val = float(s)
    except ValueError:
        return None
    return val if math.isfinite(val) else None


def _check_safe_svg_attributes(elem: ET.Element, label: str) -> None:
    for raw_k in elem.attrib:
        k = _local_tag(raw_k)
        if k.startswith("on"):
            raise ValueError(f"{label}: forbidden event attribute '{raw_k}'.")
        if k in ("href", "xlink:href"):
            raise ValueError(f"{label}: forbidden link attribute '{raw_k}'.")


def _validate_svg_primitive(tag: str, elem: ET.Element, label: str) -> None:
    if tag == "path":
        d = str(elem.attrib.get("d") or "").strip()
        if not d:
            raise ValueError(f"{label}: <path> missing 'd' attribute.")
        if not _SAFE_PATH_D_RE.match(d):
            raise ValueError(f"{label}: <path> contains unsupported characters in 'd'.")
    elif tag == "circle":
        cx = _parse_float(elem.attrib.get("cx", "0"))
        cy = _parse_float(elem.attrib.get("cy", "0"))
        r = _parse_float(elem.attrib.get("r"))
        if cx is None or cy is None or r is None or r < 0:
            raise ValueError(f"{label}: <circle> requires valid numeric cx, cy, r.")
    elif tag == "ellipse":
        cx = _parse_float(elem.attrib.get("cx", "0"))
        cy = _parse_float(elem.attrib.get("cy", "0"))
        rx = _parse_float(elem.attrib.get("rx"))
        ry = _parse_float(elem.attrib.get("ry"))
        if cx is None or cy is None or rx is None or ry is None or rx < 0 or ry < 0:
            raise ValueError(f"{label}: <ellipse> requires valid numeric cx, cy, rx, ry.")
    elif tag == "rect":
        x = _parse_float(elem.attrib.get("x", "0"))
        y = _parse_float(elem.attrib.get("y", "0"))
        w = _parse_float(elem.attrib.get("width"))
        h = _parse_float(elem.attrib.get("height"))
        if x is None or y is None or w is None or h is None or w < 0 or h < 0:
            raise ValueError(f"{label}: <rect> requires valid numeric width and height.")
    elif tag == "line":
        vals = [_parse_float(elem.attrib.get(a)) for a in ("x1", "y1", "x2", "y2")]
        if any(v is None for v in vals):
            raise ValueError(f"{label}: <line> requires valid numeric x1, y1, x2, y2.")
    elif tag in ("polyline", "polygon"):
        pts = str(elem.attrib.get("points") or "").strip()
        if not pts or not _SAFE_POINTS_RE.match(pts):
            raise ValueError(f"{label}: <{tag}> requires valid numeric 'points'.")


def validate_svg_icon_text(svg_text: str, label: str = "icon.svg") -> None:
    """Validate an SVG icon string against WorkCurriculum's safe vector allowlist."""
    if not isinstance(svg_text, str) or not svg_text.strip():
        raise ValueError(f"{label}: SVG file is empty.")
    if len(svg_text.encode("utf-8")) > MAX_ICON_FILE_BYTES:
        raise ValueError(f"{label}: SVG exceeds maximum size of {MAX_ICON_FILE_BYTES // 1024} KB.")
    if _FORBIDDEN_XML_RE.search(svg_text):
        raise ValueError(f"{label}: DOCTYPE/ENTITY declarations are not allowed in pack icons.")

    try:
        root = ET.fromstring(svg_text)
    except ET.ParseError as exc:
        raise ValueError(f"{label}: invalid XML ({exc}).") from exc

    if _local_tag(root.tag) != "svg":
        raise ValueError(f"{label}: root element must be <svg>.")

    _check_safe_svg_attributes(root, label)
    shape_count = 0

    def _walk(node: ET.Element, depth: int = 0) -> None:
        nonlocal shape_count
        if depth > MAX_SVG_GROUP_DEPTH:
            raise ValueError(f"{label}: SVG group nesting exceeds maximum depth.")
        for child in node:
            tag = _local_tag(child.tag)
            if tag in _FORBIDDEN_SVG_TAGS:
                raise ValueError(f"{label}: forbidden SVG element <{tag}>.")
            _check_safe_svg_attributes(child, label)
            if tag in _IGNORED_SVG_METADATA_TAGS:
                continue
            if tag == "g":
                _walk(child, depth + 1)
                continue
            if tag in _ALLOWED_SVG_PRIMITIVES:
                shape_count += 1
                if shape_count > MAX_ICON_SHAPES:
                    raise ValueError(f"{label}: exceeds maximum of {MAX_ICON_SHAPES} vector shapes.")
                _validate_svg_primitive(tag, child, label)

    _walk(root, 0)
    if shape_count == 0:
        raise ValueError(
            f"{label}: no supported vector primitives found "
            "(allowed: path, circle, ellipse, rect, line, polyline, polygon)."
        )


# ---------------------------------------------------------------------------
# Pack Loader
# ---------------------------------------------------------------------------

def _read_json(path: Path) -> Any:
    with path.open("r", encoding="utf-8") as fh:
        return json.load(fh)


def load_pack_dir(target_dir: Path) -> dict[str, Any]:
    """Load a single pack directory (with pack.json) or a parent dir of packs into a catalog dict."""
    target = Path(target_dir)
    if not target.is_dir():
        raise ValueError(f"Pack directory does not exist: {target}")

    if (target / "pack.json").is_file():
        pack_dirs = [target]
    else:
        pack_dirs = sorted(
            p for p in target.iterdir() if p.is_dir() and not p.name.startswith(".") and (p / "pack.json").is_file()
        )

    if not pack_dirs:
        raise ValueError(f"No pack.json found in {target}")

    packs: dict[str, dict[str, Any]] = {}
    domains: dict[str, dict[str, Any]] = {}
    skills: dict[str, dict[str, Any]] = {}
    quizzes: dict[str, dict[str, Any]] = {}
    icons: dict[str, str] = {}
    load_errors: list[str] = []

    for pdir in pack_dirs:
        try:
            pack_raw = _read_json(pdir / "pack.json")
        except (OSError, json.JSONDecodeError) as exc:
            load_errors.append(f"pack '{pdir.name}': failed to parse pack.json ({exc}).")
            continue
        if not isinstance(pack_raw, dict):
            load_errors.append(f"pack '{pdir.name}': pack.json must be a JSON object.")
            continue

        pack_id = str(pack_raw.get("id") or pdir.name)
        if pack_id in packs:
            load_errors.append(f"pack '{pack_id}': duplicate pack id.")
            continue
        pack_entry = dict(pack_raw)
        pack_entry.setdefault("icon_errors", [])
        packs[pack_id] = pack_entry

        domains_root = pdir / "domains"
        if domains_root.is_dir():
            for ddir in sorted(domains_root.iterdir()):
                if not ddir.is_dir() or ddir.name.startswith("."):
                    continue
                dfile = ddir / "domain.json"
                if dfile.is_file():
                    try:
                        d_raw = _read_json(dfile)
                    except (OSError, json.JSONDecodeError) as exc:
                        load_errors.append(f"domain '{ddir.name}': failed to parse domain.json ({exc}).")
                        continue
                    if not isinstance(d_raw, dict):
                        load_errors.append(f"domain '{ddir.name}': domain.json must be a JSON object.")
                        continue
                    did = str(d_raw.get("id") or ddir.name)
                    if did in domains:
                        load_errors.append(f"domain '{did}': duplicate domain id.")
                    else:
                        d_copy = dict(d_raw)
                        d_copy["pack_id"] = pack_id
                        domains[did] = d_copy

                qfile = ddir / "quiz.json"
                if qfile.is_file():
                    try:
                        q_raw = _read_json(qfile)
                    except (OSError, json.JSONDecodeError) as exc:
                        load_errors.append(f"quiz '{ddir.name}': failed to parse quiz.json ({exc}).")
                        continue
                    if not isinstance(q_raw, dict):
                        load_errors.append(f"quiz '{ddir.name}': quiz.json must be a JSON object.")
                        continue
                    q_did = str(q_raw.get("domain_id") or ddir.name)
                    if q_did in quizzes:
                        load_errors.append(f"quiz '{q_did}': duplicate quiz for domain.")
                    else:
                        q_copy = dict(q_raw)
                        q_copy["pack_id"] = pack_id
                        quizzes[q_did] = q_copy

                sdir = ddir / "skills"
                if sdir.is_dir():
                    for sfile in sorted(sdir.glob("*.json")):
                        if sfile.name.startswith("."):
                            continue
                        try:
                            s_raw = _read_json(sfile)
                        except (OSError, json.JSONDecodeError) as exc:
                            load_errors.append(f"skill '{sfile.name}': failed to parse JSON ({exc}).")
                            continue
                        if not isinstance(s_raw, dict):
                            load_errors.append(f"skill '{sfile.name}': must be a JSON object.")
                            continue
                        sid = str(s_raw.get("id") or f"{ddir.name}.{sfile.stem}")
                        if sid in skills:
                            load_errors.append(f"skill '{sid}': duplicate skill id.")
                        else:
                            s_copy = dict(s_raw)
                            s_copy["pack_id"] = pack_id
                            skills[sid] = s_copy

        icons_root = pdir / "icons"
        if icons_root.is_dir():
            for ifile in sorted(icons_root.glob("*.svg")):
                if ifile.name.startswith(".") or not ifile.is_file():
                    continue
                icon_key = ifile.stem.strip().lower()
                if not _ICON_NAME_RE.match(icon_key):
                    load_errors.append(
                        f"pack '{pack_id}' icon '{ifile.name}': filename must use lowercase letters, digits, '.', '_', or '-'."
                    )
                    continue
                try:
                    svg_text = ifile.read_text(encoding="utf-8")
                    validate_svg_icon_text(svg_text, label=f"pack '{pack_id}' icon '{ifile.name}'")
                    icons[icon_key] = svg_text
                except (OSError, ValueError) as exc:
                    load_errors.append(str(exc))

    return {
        "packs": packs,
        "domains": domains,
        "skills": skills,
        "quizzes": quizzes,
        "icons": icons,
        "load_errors": load_errors,
    }


# ---------------------------------------------------------------------------
# Unlock Rules & Cycle Detection
# ---------------------------------------------------------------------------

def _validate_rule_schema(
    rule: Any,
    context_label: str,
    domains: dict[str, Any],
    skills: dict[str, Any],
    domain_skill_counts: dict[str, int],
    errors: list[str],
    *,
    strict: bool = False,
    depth: int = 0,
) -> None:
    if depth > MAX_RULE_DEPTH:
        errors.append(f"{context_label}: unlock_rules nesting exceeds maximum depth ({MAX_RULE_DEPTH}).")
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
                strict=strict,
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
                strict=strict,
                depth=depth + 1,
            )
        return

    rtype = rule.get("type")
    soft_val = rule.get("soft")
    if soft_val is not None and not isinstance(soft_val, bool):
        errors.append(f"{context_label}: 'soft' must be a boolean when present (got {soft_val!r}).")
    is_soft = bool(soft_val)

    def _check_min_level(min_lvl: Any, rule_name: str) -> None:
        if not _is_number(min_lvl) or float(min_lvl) not in VALID_HALF_STEPS:
            errors.append(
                f"{context_label}: {rule_name} 'min_level' must be a half-step in 0.5..4.0 (got {min_lvl!r})."
            )
        elif strict and float(min_lvl) != int(float(min_lvl)):
            errors.append(
                f"{context_label}: {rule_name} 'min_level' must be a whole number under --strict (got {min_lvl!r})."
            )

    if rtype == "skill_min":
        sid = rule.get("skill_id")
        if not isinstance(sid, str) or not sid.strip():
            errors.append(f"{context_label}: skill_min requires non-empty 'skill_id'.")
        elif sid not in skills and not is_soft:
            errors.append(f"{context_label}: dangling skill_id '{sid}' in skill_min.")
        _check_min_level(rule.get("min_level"), "skill_min")
    elif rtype == "domain_count":
        did = rule.get("domain_id")
        count = rule.get("count")
        if not isinstance(did, str) or not did.strip():
            errors.append(f"{context_label}: domain_count requires non-empty 'domain_id'.")
        elif did not in domains and not is_soft:
            errors.append(f"{context_label}: dangling domain_id '{did}' in domain_count.")
        _check_min_level(rule.get("min_level"), "domain_count")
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
        count_per = rule.get("count_per_domain")
        core_only = rule.get("core_only", True)
        pack_id_val = rule.get("pack_id")
        if not _is_valid_ring(ring_val):
            errors.append(
                f"{context_label}: ring_breadth 'ring' must be an integer between {MIN_RING} and {MAX_RING} (got {ring_val!r})."
            )
        _check_min_level(rule.get("min_level"), "ring_breadth")
        if isinstance(count_per, bool) or not isinstance(count_per, int) or count_per < 1:
            errors.append(
                f"{context_label}: ring_breadth 'count_per_domain' must be an integer >= 1 (got {count_per!r})."
            )
        if core_only is not None and not isinstance(core_only, bool):
            errors.append(f"{context_label}: ring_breadth 'core_only' must be a boolean (got {core_only!r}).")
        if pack_id_val is not None and (not isinstance(pack_id_val, str) or not pack_id_val.strip()):
            errors.append(
                f"{context_label}: ring_breadth 'pack_id' must be a non-empty string when present (got {pack_id_val!r})."
            )
    else:
        errors.append(f"{context_label}: unknown unlock rule {rule!r}.")


def _collect_rule_deps(
    rule: Any,
    domains: dict[str, dict[str, Any]],
    depth: int = 0,
) -> list[tuple[str, str]]:
    if depth > MAX_RULE_DEPTH or not isinstance(rule, dict):
        return []
    deps: list[tuple[str, str]] = []
    for key in ("all_of", "any_of"):
        if key in rule and isinstance(rule[key], list):
            for child in rule[key]:
                deps.extend(_collect_rule_deps(child, domains, depth + 1))
    rtype = rule.get("type")
    if rtype == "skill_min" and rule.get("skill_id"):
        deps.append(("skill", str(rule["skill_id"])))
    elif rtype in ("domain_count", "domain_unlocked") and rule.get("domain_id"):
        deps.append(("domain", str(rule["domain_id"])))
    elif rtype == "ring_breadth":
        ring_val = rule.get("ring")
        if _is_valid_ring(ring_val):
            target_pack = rule.get("pack_id")
            for did, dom in domains.items():
                if dom.get("ring") != ring_val:
                    continue
                if isinstance(target_pack, str) and target_pack.strip() and dom.get("pack_id") != target_pack.strip():
                    continue
                deps.append(("domain", did))
    return deps


def detect_cycles(catalog: dict[str, Any]) -> list[list[str]]:
    domains = catalog.get("domains") or {}
    skills = catalog.get("skills") or {}
    adj: dict[str, list[str]] = {}

    for did, dom in domains.items():
        adj[f"domain:{did}"] = [f"{k}:{t}" for k, t in _collect_rule_deps(dom.get("unlock_rules"), domains)]

    for sid, sk in skills.items():
        targets: list[str] = []
        did = sk.get("domain_id")
        if did:
            targets.append(f"domain:{did}")
        for k, t in _collect_rule_deps(sk.get("unlock_rules"), domains):
            targets.append(f"{k}:{t}")
        adj[f"skill:{sid}"] = targets

    color: dict[str, int] = {}
    stack: list[str] = []
    cycles: list[list[str]] = []
    seen_sigs: set[tuple[str, ...]] = set()

    def _dfs(u: str) -> None:
        color[u] = 1
        stack.append(u)
        for v in adj.get(u, ()):
            st = color.get(v, 0)
            if st == 1:
                idx = stack.index(v)
                cyc = stack[idx:] + [v]
                sig = tuple(sorted(cyc[:-1]))
                if sig not in seen_sigs:
                    seen_sigs.add(sig)
                    cycles.append(cyc)
            elif st == 0 and v in adj:
                _dfs(v)
        stack.pop()
        color[u] = 2

    for node in sorted(adj):
        if color.get(node, 0) == 0:
            _dfs(node)
    return cycles


# ---------------------------------------------------------------------------
# Resource & Quiz Validation
# ---------------------------------------------------------------------------

def validate_resources(
    resources: Any,
    context_label: str,
    *,
    internal_hosts: Optional[set[str]] = None,
) -> list[str]:
    if resources is None:
        return []
    errors: list[str] = []
    if not isinstance(resources, list):
        return [f"{context_label}: 'resources' must be a list of objects."]

    allowed_internal = internal_hosts or set()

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
        if not isinstance(rtype, str) or rtype not in VALID_RESOURCE_TYPES:
            errors.append(
                f"{r_label}: 'type' must be one of {sorted(VALID_RESOURCE_TYPES)} (got {rtype!r})."
            )

        exp_level = res.get("experience_level")
        age_band = res.get("age_band")
        if exp_level is None and age_band is None:
            errors.append(
                f"{r_label}: must include 'experience_level' ({sorted(VALID_EXPERIENCE_LEVELS)}) "
                f"or legacy 'age_band' ({sorted(VALID_AGE_BANDS)})."
            )
        else:
            if exp_level is not None and (not isinstance(exp_level, str) or exp_level not in VALID_EXPERIENCE_LEVELS):
                errors.append(
                    f"{r_label}: 'experience_level' must be one of {sorted(VALID_EXPERIENCE_LEVELS)} (got {exp_level!r})."
                )
            if age_band is not None and (not isinstance(age_band, str) or age_band not in VALID_AGE_BANDS):
                errors.append(
                    f"{r_label}: 'age_band' must be one of {sorted(VALID_AGE_BANDS)} (got {age_band!r})."
                )

        covers = res.get("covers_levels")
        if not isinstance(covers, list) or len(covers) == 0:
            errors.append(f"{r_label}: 'covers_levels' must be a non-empty subset of ['2.0', '3.0', '4.0'].")
        else:
            invalid = [lv for lv in covers if not isinstance(lv, str) or lv not in VALID_RESOURCE_LEVELS]
            if invalid:
                errors.append(f"{r_label}: 'covers_levels' contains invalid values {invalid!r}.")

        url = res.get("url")
        if rtype in URL_REQUIRED_RESOURCE_TYPES:
            if not isinstance(url, str) or not url.strip():
                errors.append(f"{r_label}: 'url' is required when type is {rtype!r}.")
        if url is not None:
            if not isinstance(url, str):
                errors.append(f"{r_label}: 'url' must be a string (got {type(url).__name__}).")
            elif url.strip() != "":
                cleaned = url.strip()
                parsed = urllib.parse.urlparse(cleaned)
                if (
                    _CONTROL_CHARS_RE.search(url)
                    or parsed.scheme != "https"
                    or not parsed.netloc
                    or not parsed.hostname
                    or parsed.username is not None
                    or parsed.password is not None
                    or any(ch.isspace() for ch in cleaned)
                ):
                    errors.append(
                        f"{r_label}: 'url' must start with 'https://' and include a valid host without credentials or control characters (got {url!r})."
                    )
                elif rtype in INTERNAL_HOST_CHECK_RESOURCE_TYPES and allowed_internal:
                    hostname = (parsed.hostname or "").lower()
                    if not hostname or not _host_allowed(hostname, allowed_internal):
                        errors.append(
                            f"{r_label}: host '{hostname}' is not permitted by WC_INTERNAL_RESOURCE_HOSTS."
                        )

        isbn = res.get("isbn")
        if isbn is not None:
            if not isinstance(isbn, str):
                errors.append(f"{r_label}: 'isbn' must be a string when present.")
            elif rtype == "book" and isbn.strip() and not _is_valid_isbn13(isbn.strip()):
                errors.append(f"{r_label}: book 'isbn' failed ISBN-13 check digit ({isbn!r}).")

        co_rev = res.get("co_review_recommended")
        if co_rev is not None and not isinstance(co_rev, bool):
            errors.append(f"{r_label}: 'co_review_recommended' must be a boolean when present.")

    return errors


def _validate_quiz_v2(
    q_did: str,
    did: Any,
    quiz: dict[str, Any],
    domains: dict[str, Any],
    skills: dict[str, Any],
    errors: list[str],
    *,
    strict: bool = False,
) -> None:
    sv = quiz.get("schema_version")
    if isinstance(sv, bool) or sv != 2:
        errors.append(f"quiz '{q_did}': v2 quiz must have integer 'schema_version': 2 (got {sv!r}).")

    max_level = quiz.get("max_level")
    if not _is_number(max_level):
        errors.append(f"quiz '{q_did}': v2 quiz requires numeric 'max_level' <= 2.0 (got {max_level!r}).")
    else:
        max_f = float(max_level)
        if max_f > 2.0:
            errors.append(f"quiz '{q_did}': v2 quiz 'max_level' {max_f} exceeds strict maximum 2.0.")
        elif max_f not in VALID_QUIZ_V2_MAX_LEVELS:
            errors.append(f"quiz '{q_did}': v2 quiz 'max_level' {max_f} must be a half-step in 0.5..2.0.")

    partial_coverage = quiz.get("partial_coverage", False)
    if not isinstance(partial_coverage, bool):
        errors.append(f"quiz '{q_did}': 'partial_coverage' must be a boolean when present (got {partial_coverage!r}).")
        partial_coverage = False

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
                errors.append(f"{sc_label}: must have 3-4 questions per skill (got {len(questions)}).")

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
                errors.append(f"{q_label}: 'criterion_index' must be a non-negative integer (got {c_idx!r}).")
            elif criteria_count is not None:
                if c_idx >= criteria_count:
                    errors.append(
                        f"{q_label}: 'criterion_index' {c_idx} out of range for scale['2.0'].criteria (len={criteria_count})."
                    )
                else:
                    covered_criteria.add(c_idx)

            crit_safety = q.get("critical_safety")
            if crit_safety is not None and not isinstance(crit_safety, bool):
                errors.append(f"{q_label}: 'critical_safety' must be a boolean when present (got {crit_safety!r}).")

            options = q.get("options")
            if not isinstance(options, list) or len(options) == 0:
                errors.append(f"{q_label}: 'options' must be a non-empty list.")
                continue

            correct_count = 0
            unsure_count = 0
            non_unsure_count = 0
            seen_option_ids: set[str] = set()
            correct_len = 0
            wrong_lens: list[int] = []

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
                label_txt = opt.get("label")
                if not isinstance(label_txt, str) or not label_txt.strip():
                    errors.append(f"{o_label}: missing or empty 'label'.")
                is_correct = opt.get("correct")
                if not isinstance(is_correct, bool):
                    errors.append(f"{o_label}: 'correct' must be a boolean (got {is_correct!r}).")
                elif is_correct:
                    correct_count += 1
                    correct_len = len(str(label_txt or ""))

                is_unsure = opt.get("is_unsure")
                if is_unsure is not None and not isinstance(is_unsure, bool):
                    errors.append(f"{o_label}: 'is_unsure' must be a boolean when present (got {is_unsure!r}).")
                if is_unsure is True:
                    unsure_count += 1
                    if is_correct is True:
                        errors.append(f"{o_label}: 'is_unsure: true' option must not also have 'correct: true'.")
                else:
                    non_unsure_count += 1
                    if is_correct is False:
                        wrong_lens.append(len(str(label_txt or "")))

            if correct_count != 1:
                errors.append(f"{q_label}: must have exactly 1 option with 'correct: true' (got {correct_count}).")
            if unsure_count != 1:
                errors.append(f"{q_label}: must have exactly 1 option with 'is_unsure: true' (got {unsure_count}).")
            if non_unsure_count < 3 or non_unsure_count > 4:
                errors.append(
                    f"{q_label}: must have 3-4 non-unsure options plus 1 'is_unsure: true' option (got {non_unsure_count} non-unsure)."
                )
            if strict and correct_count == 1 and wrong_lens:
                max_wrong = max(wrong_lens)
                if correct_len > max_wrong * 1.65 and (correct_len - max_wrong) >= 25:
                    errors.append(
                        f"{q_label}: severe option-length bias detected (correct={correct_len} chars vs max_wrong={max_wrong} chars)."
                    )

        if valid_skill and criteria_count is not None and criteria_count > 0:
            missing_criteria = sorted(set(range(criteria_count)) - covered_criteria)
            if missing_criteria:
                errors.append(
                    f"{sc_label}: skill '{sc_sid}' is missing questions covering scale['2.0'].criteria indices {missing_criteria}."
                )

    if not partial_coverage and isinstance(did, str) and did in domains:
        domain_skills = {
            sid for sid, sk in skills.items() if isinstance(sk, dict) and sk.get("domain_id") == did
        }
        missing_skills = sorted(domain_skills - seen_skill_ids)
        if missing_skills:
            errors.append(
                f"quiz '{q_did}': v2 quiz must cover 100% of domain '{did}' skills (or set 'partial_coverage': true); missing {missing_skills}."
            )


# ---------------------------------------------------------------------------
# Workplace Method I Linter
# ---------------------------------------------------------------------------

def lint_workplace_catalog(
    catalog: dict[str, Any],
    *,
    require_workplace_fields: bool = True,
) -> list[str]:
    """Run WorkCurriculum Method I, Developmental Firewall, and EPA structural lint checks."""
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
            issues.append(
                f"{location}: hardcoded due date/deadline found (deadlines belong outside WorkCurriculum) -> {text!r}"
            )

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
        if stype not in VALID_SKILL_TYPES:
            issues.append(f"skill '{sid}': invalid skill_type {stype!r} (expected one of {sorted(VALID_SKILL_TYPES)}).")

        # Individual skills (ind-*) must never be peer-mentorable
        if str(sid).startswith("ind-"):
            if sk.get("peer_mentorable") is not False:
                issues.append(
                    f"skill '{sid}': individual-track 'ind-*' skill must explicitly set 'peer_mentorable': false."
                )

        # EPA work_activity structural checks
        work_context = sk.get("work_context")
        if stype == "work_activity":
            if not isinstance(work_context, list) or len(work_context) == 0:
                issues.append(
                    f"skill '{sid}': work_activity skill must include a non-empty 'work_context' list of swappable contexts."
                )
        if work_context is not None:
            if not isinstance(work_context, list):
                issues.append(f"skill '{sid}': 'work_context' must be a list of strings.")
            else:
                if len(work_context) > 20:
                    issues.append(
                        f"skill '{sid}': 'work_context' exceeds maximum of 20 items (got {len(work_context)})."
                    )
                for idx, ctx in enumerate(work_context):
                    if not isinstance(ctx, str) or not ctx.strip():
                        issues.append(f"skill '{sid}'.work_context[{idx}]: must be a non-empty string.")
                        continue
                    if len(ctx.strip()) > 240:
                        issues.append(
                            f"skill '{sid}'.work_context[{idx}]: exceeds maximum length of 240 characters."
                        )
                    _scan_banned(ctx, f"skill '{sid}'.work_context[{idx}]")
                    if TICKET_ID_RE.search(ctx):
                        issues.append(
                            f"skill '{sid}'.work_context[{idx}]: hardcoded ticket ID found (tickets belong in external trackers) -> {ctx!r}"
                        )
                    if WORK_CONTEXT_DUE_DATE_RE.search(ctx):
                        issues.append(
                            f"skill '{sid}'.work_context[{idx}]: hardcoded due date/deadline found (deadlines belong outside WorkCurriculum) -> {ctx!r}"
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
                            f"skill '{sid}'.scale['{lvl}'].criteria[{idx}]: hardcoded ticket ID found -> {txt!r}"
                        )
                    if lvl == "3.0":
                        for pat, reason in UNBOUNDED_3_0_VEHICLE_PATTERNS:
                            if pat.search(txt):
                                issues.append(
                                    f"skill '{sid}'.scale['3.0'].criteria[{idx}]: {reason} -> {txt!r}"
                                )

            if require_workplace_fields:
                t4_label = str((scale.get("4.0") or {}).get("label") or "").lower()
                if "complete at least one" not in t4_label and "voluntary" not in t4_label and "optional" not in t4_label:
                    issues.append(
                        f"skill '{sid}': scale['4.0'].label should clarify voluntary / 'Complete at least one' (got {t4_label!r})."
                    )

        if require_workplace_fields:
            exp_lvl = sk.get("experience_level")
            if exp_lvl is not None and exp_lvl not in VALID_EXPERIENCE_LEVELS:
                issues.append(
                    f"skill '{sid}': invalid 'experience_level' {exp_lvl!r} (allowed: {sorted(VALID_EXPERIENCE_LEVELS)})."
                )
            for ridx, res in enumerate(sk.get("resources") or []):
                if not isinstance(res, dict):
                    continue
                for rfield in ("title", "notes"):
                    rval = str(res.get(rfield) or "")
                    if rval:
                        _scan_banned(rval, f"skill '{sid}'.resources[{ridx}].{rfield}")
                rtype = res.get("type")
                if rtype not in VALID_RESOURCE_TYPES:
                    issues.append(
                        f"skill '{sid}'.resources[{ridx}]: invalid resource type {rtype!r}."
                    )
                res_exp = res.get("experience_level")
                if res_exp is None or res_exp not in VALID_EXPERIENCE_LEVELS:
                    issues.append(
                        f"skill '{sid}'.resources[{ridx}]: strict workplace resources must set valid 'experience_level' "
                        f"({sorted(VALID_EXPERIENCE_LEVELS)}); legacy 'age_band' alone is not accepted in --strict mode."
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


# ---------------------------------------------------------------------------
# Full Pack Validation
# ---------------------------------------------------------------------------

def validate_catalog(
    catalog: dict[str, Any],
    *,
    strict: bool = False,
    internal_hosts: Optional[set[str]] = None,
) -> list[str]:
    """Validate schemas, unlock DAG, Day-1 roots, resources, quiz v2, icons, and Workplace Method I rules."""
    errors: list[str] = list(catalog.get("load_errors") or [])
    packs = catalog.get("packs") or {}
    domains = catalog.get("domains") or {}
    skills = catalog.get("skills") or {}
    quizzes = catalog.get("quizzes") or {}

    icons = catalog.get("icons") or {}
    if len(domains) > MAX_IMPORT_DOMAINS:
        errors.append(f"Catalog exceeds maximum of {MAX_IMPORT_DOMAINS} domains (got {len(domains)}).")
    if len(skills) > MAX_IMPORT_SKILLS:
        errors.append(f"Catalog exceeds maximum of {MAX_IMPORT_SKILLS} skills (got {len(skills)}).")
    if len(quizzes) > MAX_IMPORT_QUIZZES:
        errors.append(f"Catalog exceeds maximum of {MAX_IMPORT_QUIZZES} quizzes (got {len(quizzes)}).")
    if len(icons) > MAX_IMPORT_ICONS:
        errors.append(f"Catalog exceeds maximum of {MAX_IMPORT_ICONS} icons (got {len(icons)}).")

    if not packs:
        errors.append("No curriculum packs found.")

    for pid, pack in sorted(packs.items()):
        if not isinstance(pack, dict):
            errors.append(f"pack '{pid}': must be an object.")
            continue
        for field in ("id", "name", "version"):
            val = pack.get(field)
            if not isinstance(val, str) or not val.strip():
                errors.append(f"pack '{pid}': missing or empty required field '{field}'.")
        if pack.get("id") and pack.get("id") != pid:
            errors.append(f"pack '{pid}': id '{pack.get('id')}' does not match key '{pid}'.")
        if isinstance(pack.get("id"), str) and pack.get("id") and not PACK_ID_RE.match(pack["id"]):
            errors.append(
                f"pack '{pid}': id '{pack['id']}' must match ^[a-z0-9][a-z0-9_-]{{0,63}}$ (max 64 chars, no dots)."
            )
        rt = pack.get("ring_titles")
        if rt is not None:
            if not isinstance(rt, dict):
                errors.append(f"pack '{pid}': 'ring_titles' must be an object.")
            else:
                for rk, rv in rt.items():
                    try:
                        r_int = int(rk)
                    except (TypeError, ValueError):
                        r_int = -1
                    if not (MIN_RING <= r_int <= MAX_RING) or not isinstance(rv, str) or not rv.strip():
                        errors.append(f"pack '{pid}': invalid ring_titles entry {rk!r}: {rv!r}.")

    domain_skill_counts: dict[str, int] = {did: 0 for did in domains}
    for sk in skills.values():
        if isinstance(sk, dict) and sk.get("domain_id") in domain_skill_counts:
            domain_skill_counts[sk["domain_id"]] += 1

    for did, dom in sorted(domains.items()):
        if not isinstance(dom, dict):
            errors.append(f"domain '{did}': must be an object.")
            continue
        for field in ("id", "name", "short_name", "description"):
            val = dom.get(field)
            if not isinstance(val, str) or not val.strip():
                errors.append(f"domain '{did}': missing or empty required field '{field}'.")
        if dom.get("id") and dom.get("id") != did:
            errors.append(f"domain '{did}': id '{dom.get('id')}' does not match key '{did}'.")
        if isinstance(dom.get("id"), str) and dom.get("id") and not DOMAIN_ID_RE.match(dom["id"]):
            errors.append(
                f"domain '{did}': id '{dom['id']}' must match ^[a-z0-9][a-z0-9_-]{{0,63}}$ (max 64 chars)."
            )
        if not _is_valid_ring(dom.get("ring")):
            errors.append(
                f"domain '{did}': 'ring' must be an integer between {MIN_RING} and {MAX_RING} (got {dom.get('ring')!r})."
            )
        if not _is_number(dom.get("order")):
            errors.append(f"domain '{did}': 'order' must be a number (got {dom.get('order')!r}).")
        _validate_rule_schema(
            dom.get("unlock_rules"),
            f"domain '{did}'",
            domains,
            skills,
            domain_skill_counts,
            errors,
            strict=strict,
        )

    for sid, sk in sorted(skills.items()):
        if not isinstance(sk, dict):
            errors.append(f"skill '{sid}': must be an object.")
            continue
        for field in ("id", "domain_id", "name", "summary"):
            val = sk.get(field)
            if not isinstance(val, str) or not val.strip():
                errors.append(f"skill '{sid}': missing or empty required field '{field}'.")
        if sk.get("id") and sk.get("id") != sid:
            errors.append(f"skill '{sid}': id '{sk.get('id')}' does not match key '{sid}'.")
        if isinstance(sk.get("id"), str) and sk.get("id") and not SKILL_ID_RE.match(sk["id"]):
            errors.append(
                f"skill '{sid}': id '{sk['id']}' must match '<domain_id>.<slug>' (each segment 1-64 lowercase chars/digits/_/-)."
            )
        did = sk.get("domain_id")
        if isinstance(did, str) and did and isinstance(sk.get("id"), str) and sk.get("id"):
            if not sk["id"].startswith(f"{did}."):
                errors.append(f"skill '{sid}': id must start with '{did}.' to match its domain_id.")
        if isinstance(did, str) and did and did not in domains:
            errors.append(f"skill '{sid}': dangling domain_id '{did}'.")
        if not _is_number(sk.get("order")):
            errors.append(f"skill '{sid}': 'order' must be a number (got {sk.get('order')!r}).")

        stype = sk.get("skill_type")
        if stype is not None:
            if not isinstance(stype, str) or stype not in VALID_SKILL_TYPES:
                errors.append(
                    f"skill '{sid}': 'skill_type' must be one of {sorted(VALID_SKILL_TYPES)} (got {stype!r})."
                )
            else:
                dom_obj = domains.get(did) if isinstance(did, str) else None
                if (
                    isinstance(dom_obj, dict)
                    and dom_obj.get("ring") == 1
                    and is_empty_unlock_rule(sk.get("unlock_rules"))
                    and stype == "habit"
                ):
                    errors.append(
                        f"skill '{sid}': Ring 1 Day-1 root skill cannot have skill_type='habit'."
                    )

        pm = sk.get("peer_mentorable")
        if pm is not None and not isinstance(pm, bool):
            errors.append(f"skill '{sid}': 'peer_mentorable' must be a boolean when present (got {pm!r}).")

        exp_lvl = sk.get("experience_level")
        if exp_lvl is not None and (not isinstance(exp_lvl, str) or exp_lvl not in VALID_EXPERIENCE_LEVELS):
            errors.append(
                f"skill '{sid}': 'experience_level' must be one of {sorted(VALID_EXPERIENCE_LEVELS)} (got {exp_lvl!r})."
            )

        if "resources" in sk and sk.get("resources") is not None:
            errors.extend(validate_resources(sk.get("resources"), f"skill '{sid}'", internal_hosts=internal_hosts))

        scale = sk.get("scale")
        if not isinstance(scale, dict):
            errors.append(f"skill '{sid}': missing or invalid 'scale' object.")
        else:
            keys = set(scale.keys())
            if keys != VALID_SCALE_KEYS:
                errors.append(
                    f"skill '{sid}': scale keys must be exactly ['2.0', '3.0', '4.0'] "
                    f"(missing={sorted(VALID_SCALE_KEYS - keys)}, extra={sorted(keys - VALID_SCALE_KEYS)})."
                )
            for lvl in sorted(VALID_SCALE_KEYS & keys):
                lvl_obj = scale.get(lvl)
                if not isinstance(lvl_obj, dict):
                    errors.append(f"skill '{sid}': scale['{lvl}'] must be an object.")
                    continue
                if not isinstance(lvl_obj.get("label"), str) or not lvl_obj["label"].strip():
                    errors.append(f"skill '{sid}': scale['{lvl}'].label must be a non-empty string.")
                criteria = lvl_obj.get("criteria")
                if not isinstance(criteria, list) or len(criteria) == 0:
                    errors.append(f"skill '{sid}': scale['{lvl}'].criteria must be a non-empty list.")
                else:
                    for idx, crit in enumerate(criteria):
                        if not isinstance(crit, str) or not crit.strip():
                            errors.append(f"skill '{sid}': scale['{lvl}'].criteria[{idx}] must be a non-empty string.")

        _validate_rule_schema(
            sk.get("unlock_rules"),
            f"skill '{sid}'",
            domains,
            skills,
            domain_skill_counts,
            errors,
            strict=strict,
        )

    for q_did, quiz in sorted(quizzes.items()):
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
        _validate_quiz_v2(q_did, did, quiz, domains, skills, errors, strict=strict)

    for cyc in detect_cycles(catalog):
        errors.append(f"dependency cycle detected: {' -> '.join(cyc)}")

    errors.extend(lint_workplace_catalog(catalog, require_workplace_fields=strict))
    return errors


def validate_pack(
    pack_dir: Path,
    *,
    strict: bool = False,
    internal_hosts: Optional[set[str]] = None,
) -> dict[str, Any]:
    """Load and validate a pack directory, returning structured report dict."""
    catalog = load_pack_dir(pack_dir)
    errors = validate_catalog(catalog, strict=strict, internal_hosts=internal_hosts)

    ring1_domains = {did for did, d in catalog["domains"].items() if d.get("ring") == 1}
    day1_roots = sorted(
        sid
        for sid, sk in catalog["skills"].items()
        if sk.get("domain_id") in ring1_domains and is_empty_unlock_rule(sk.get("unlock_rules"))
    )
    return {
        "ok": len(errors) == 0,
        "pack_dir": str(Path(pack_dir).resolve()),
        "strict": strict,
        "summary": {
            "packs": len(catalog["packs"]),
            "domains": len(catalog["domains"]),
            "skills": len(catalog["skills"]),
            "quizzes": len(catalog["quizzes"]),
            "icons": len(catalog["icons"]),
            "day1_roots": len(day1_roots),
        },
        "errors": errors,
    }


def main(argv: Optional[list[str]] = None) -> int:
    parser = argparse.ArgumentParser(
        description="Validate a WorkCurriculum pack directory (schemas, DAG, quiz v2, SVG safety, Workplace Method I lint)."
    )
    parser.add_argument("pack_dir", type=Path, help="Path to a pack directory (containing pack.json) or parent folder of packs.")
    parser.add_argument(
        "--strict",
        action="store_true",
        help="Enforce strict workplace authoring gates (whole-number unlock gates, 4.0 voluntary label, quiz length-bias check).",
    )
    parser.add_argument(
        "--json",
        action="store_true",
        dest="as_json",
        help="Emit machine-readable JSON output.",
    )
    parser.add_argument(
        "--internal-hosts",
        type=str,
        default=None,
        help="Comma-separated allowlist of hostnames for internal/runbook/sandbox https:// URLs (defaults to WC_INTERNAL_RESOURCE_HOSTS env var).",
    )
    args = parser.parse_args(argv)

    raw_hosts = args.internal_hosts if args.internal_hosts is not None else os.environ.get("WC_INTERNAL_RESOURCE_HOSTS", "")
    internal_hosts = _parse_internal_hosts(raw_hosts)

    try:
        report = validate_pack(args.pack_dir, strict=args.strict, internal_hosts=internal_hosts)
    except ValueError as exc:
        if args.as_json:
            print(json.dumps({"ok": False, "errors": [str(exc)]}, indent=2))
        else:
            print(f"ERROR: {exc}", file=sys.stderr)
        return 1

    if args.as_json:
        print(json.dumps(report, indent=2))
        return 0 if report["ok"] else 1

    s = report["summary"]
    print("WorkCurriculum Pack Validation Report")
    print("=====================================")
    print(f"Target dir : {report['pack_dir']}")
    print(f"Strict     : {'yes' if report['strict'] else 'no'}")
    print(
        f"Contents   : {s['packs']} pack(s), {s['domains']} domain(s), "
        f"{s['skills']} skill(s), {s['quizzes']} quiz(zes), {s['icons']} icon(s)"
    )
    print(f"Day-1 roots: {s['day1_roots']}")

    if not report["ok"]:
        print(f"\nValidation FAILED ({len(report['errors'])} error(s)):")
        for idx, err in enumerate(report["errors"], start=1):
            print(f"  {idx}. {err}")
        return 1

    print("\nValidation PASSED: 0 errors.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
