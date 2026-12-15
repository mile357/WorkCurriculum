#!/usr/bin/env python3
"""Generate a compact, secret-free Markdown dossier for on-demand Persona Simulations.

Usage:
    python3 scripts/persona_sim_brief.py --pack builder/examples/incident-response-starter
    python3 scripts/persona_sim_brief.py --bundle /tmp/starter-bundle.json
    python3 scripts/persona_sim_brief.py --pack packs/life-ring-1 --max-skills 20
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any, Dict, List

ROOT_DIR = Path(__file__).resolve().parent.parent


def _is_empty_unlock_rule(rule: Any) -> bool:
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


def _load_single_pack_dir(pack_dir: Path) -> Dict[str, Any]:
    pack_meta = json.loads((pack_dir / "pack.json").read_text(encoding="utf-8"))
    domains: Dict[str, Any] = {}
    skills: Dict[str, Any] = {}
    quizzes: Dict[str, Any] = {}
    dom_root = pack_dir / "domains"
    if dom_root.is_dir():
        for ddir in sorted(p for p in dom_root.iterdir() if p.is_dir() and not p.name.startswith(".")):
            dfile = ddir / "domain.json"
            if dfile.is_file():
                d = json.loads(dfile.read_text(encoding="utf-8"))
                domains[str(d.get("id") or ddir.name)] = d
            qfile = ddir / "quiz.json"
            if qfile.is_file():
                q = json.loads(qfile.read_text(encoding="utf-8"))
                quizzes[str(q.get("domain_id") or ddir.name)] = q
            sdir = ddir / "skills"
            if sdir.is_dir():
                for sfile in sorted(sdir.glob("*.json")):
                    if sfile.name.startswith("."):
                        continue
                    s = json.loads(sfile.read_text(encoding="utf-8"))
                    skills[str(s.get("id") or f"{ddir.name}.{sfile.stem}")] = s
    return {
        "packs": {str(pack_meta.get("id") or pack_dir.name): pack_meta},
        "domains": domains,
        "skills": skills,
        "quizzes": quizzes,
    }


def _load_from_pack_dir(pack_dir: Path) -> Dict[str, Any]:
    # Support passing either a single pack directory (contains pack.json) or a parent directory of packs
    if (pack_dir / "pack.json").is_file():
        return _load_single_pack_dir(pack_dir)
    merged: Dict[str, Dict[str, Any]] = {"packs": {}, "domains": {}, "skills": {}, "quizzes": {}}
    if pack_dir.is_dir():
        for sub in sorted(p for p in pack_dir.iterdir() if p.is_dir() and (p / "pack.json").is_file()):
            part = _load_single_pack_dir(sub)
            for k in merged:
                merged[k].update(part[k])
    return merged


def _load_from_bundle(bundle_path: Path) -> Dict[str, Any]:
    raw = json.loads(bundle_path.read_text(encoding="utf-8"))
    inner = raw.get("bundle") if isinstance(raw, dict) and isinstance(raw.get("bundle"), dict) else raw
    pack_meta = inner.get("pack") or {}
    domains = {str(d.get("id")): d for d in (inner.get("domains") or []) if isinstance(d, dict)}
    skills = {str(s.get("id")): s for s in (inner.get("skills") or []) if isinstance(s, dict)}
    quizzes = {str(q.get("domain_id")): q for q in (inner.get("quizzes") or []) if isinstance(q, dict)}
    return {
        "packs": {str(pack_meta.get("id") or "bundle"): pack_meta},
        "domains": domains,
        "skills": skills,
        "quizzes": quizzes,
    }


def render_dossier(cat: Dict[str, Any], source_label: str, max_skills: int = 30) -> str:
    lines: List[str] = []
    pack_list = list((cat.get("packs") or {}).values())
    domains = cat.get("domains") or {}
    skills = cat.get("skills") or {}
    quizzes = cat.get("quizzes") or {}

    day1_roots = [
        sid
        for sid, sk in sorted(skills.items())
        if _is_empty_unlock_rule(sk.get("unlock_rules"))
        and _is_empty_unlock_rule((domains.get(sk.get("domain_id", "")) or {}).get("unlock_rules"))
    ]

    lines.append(f"# Persona Simulation Dossier — `{source_label}`")
    lines.append("")
    lines.append("## Overview")
    for p in pack_list:
        lines.append(f"- **Pack**: `{p.get('id')}` — {p.get('name')} (v{p.get('version', '?')})")
        if p.get("description"):
            lines.append(f"  - {p.get('description')}")
    lines.append(
        f"- **Totals**: {len(domains)} domain(s), {len(skills)} skill(s), "
        f"{len(quizzes)} quiz(zes), {len(day1_roots)} Day-1 unlocked root skill(s)"
    )
    if day1_roots:
        lines.append(f"- **Day-1 Roots**: {', '.join(f'`{s}`' for s in day1_roots[:12])}")
    lines.append("")

    lines.append("## Domains & Unlock Rules")
    for did, dom in sorted(domains.items(), key=lambda kv: (kv[1].get("ring", 1), kv[1].get("order", 999), kv[0])):
        unlock = dom.get("unlock_rules")
        unlock_str = "Unlocked Day 1" if _is_empty_unlock_rule(unlock) else json.dumps(unlock)
        lines.append(f"- **`{did}`** (Ring {dom.get('ring', 1)}): {dom.get('name')} — {dom.get('description', '')}")
        lines.append(f"  - Unlock: `{unlock_str}`")
    lines.append("")

    lines.append("## Skills (Proficiency Scales & Work Contexts)")
    sorted_skills = sorted(skills.items(), key=lambda kv: (kv[1].get("domain_id", ""), kv[1].get("order", 999), kv[0]))
    for sid, sk in sorted_skills[:max_skills]:
        stype = sk.get("skill_type") or "capability"
        peer = sk.get("peer_mentorable", True)
        lines.append(f"### `{sid}` — {sk.get('name')} (`{stype}`, peer_mentorable={peer})")
        lines.append(f"- **Summary**: {sk.get('summary', '')}")
        if not _is_empty_unlock_rule(sk.get("unlock_rules")):
            lines.append(f"- **Unlock**: `{json.dumps(sk.get('unlock_rules'))}`")
        wc = sk.get("work_context") or []
        if wc:
            lines.append(f"- **Applied Work Contexts (2.0+)**: {'; '.join(str(x) for x in wc)}")
        scale = sk.get("scale") or {}
        for lvl in ("2.0", "3.0", "4.0"):
            tier = scale.get(lvl) or {}
            crit = tier.get("criteria") or []
            lines.append(f"- **{lvl} ({tier.get('label', '')})**:")
            for c in crit:
                lines.append(f"  - {c}")
        res_list = sk.get("resources") or []
        if res_list:
            res_summary = ", ".join(
                f"{r.get('title')} [{r.get('type')}/{r.get('experience_level') or r.get('age_band') or '?'}]"
                for r in res_list
            )
            lines.append(f"- **Resources**: {res_summary}")
        lines.append("")
    if len(sorted_skills) > max_skills:
        lines.append(f"*(Truncated: showing {max_skills} of {len(sorted_skills)} skills; pass `--max-skills` to expand.)*")
        lines.append("")

    if quizzes:
        lines.append("## Level 2.0 Knowledge Checks (Sample)")
        for did, q in sorted(quizzes.items()):
            checks = q.get("skill_checks") or []
            q_count = sum(len(sc.get("questions") or []) for sc in checks)
            schema_ver = int(q.get("schema_version") or (2 if checks else 1))
            lines.append(
                f"- **`{did}`**: schema v{schema_ver}, max_level={q.get('max_level')}, "
                f"partial_coverage={bool(q.get('partial_coverage'))}, {len(checks)} skill(s), {q_count} question(s)"
            )
            for sc in checks[:2]:
                for item in (sc.get("questions") or [])[:1]:
                    lines.append(f"  - Sample (`{sc.get('skill_id')}`): {item.get('prompt')}")
        lines.append("")

    return "\n".join(lines).rstrip() + "\n"


def main(argv: List[str]) -> int:
    parser = argparse.ArgumentParser(description="Build a Persona Simulation dossier for a WorkCurriculum pack or bundle.")
    src = parser.add_mutually_exclusive_group()
    src.add_argument("--pack", type=Path, help="Path to a pack folder (or packs/ directory)")
    src.add_argument("--bundle", type=Path, help="Path to an exported JSON import bundle")
    parser.add_argument("--max-skills", type=int, default=30, help="Maximum skills to include in full detail (default: 30)")
    args = parser.parse_args(argv)

    if args.bundle:
        cat = _load_from_bundle(args.bundle)
        label = str(args.bundle)
    else:
        target = args.pack or (ROOT_DIR / "builder" / "examples" / "incident-response-starter")
        cat = _load_from_pack_dir(target)
        label = str(target)

    print(render_dossier(cat, label, max_skills=args.max_skills))
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
