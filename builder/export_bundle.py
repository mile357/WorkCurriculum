#!/usr/bin/env python3
"""Export a WorkCurriculum pack directory into a single JSON bundle for POST /api/curricula/import.

Zero dependencies outside the Python 3 standard library. Safe to copy directly
into the standalone `mile357/WorkCurriculumBuilder` template repository.

Usage:
    python3 export_bundle.py <pack_dir> [-o bundle.json] [--scope shared_db|individual] [--owner-user-id N] [--validate] [--strict]
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path
from typing import Any, Optional

# Ensure sibling validate.py is importable regardless of current working directory
_BUILDER_DIR = Path(__file__).resolve().parent
if str(_BUILDER_DIR) not in sys.path:
    sys.path.insert(0, str(_BUILDER_DIR))

from validate import _parse_internal_hosts, validate_catalog, validate_svg_icon_text  # noqa: E402

VALID_SCOPES = ("shared_db", "individual")


def _read_json(path: Path) -> Any:
    with path.open("r", encoding="utf-8") as fh:
        return json.load(fh)


def build_import_payload(
    pack_dir: Path,
    *,
    scope: str = "shared_db",
    owner_user_id: Optional[int] = None,
    validate: bool = False,
    strict: bool = False,
    internal_hosts: Optional[set[str]] = None,
) -> dict[str, Any]:
    """Read a single pack directory and return the POST /api/curricula/import JSON payload."""
    pdir = Path(pack_dir)
    if scope not in VALID_SCOPES:
        raise ValueError(f"Invalid scope {scope!r}; must be one of {VALID_SCOPES}.")
    if owner_user_id is not None and (isinstance(owner_user_id, bool) or not isinstance(owner_user_id, int) or owner_user_id < 1):
        raise ValueError("owner_user_id must be a positive integer.")
    if not pdir.is_dir() or not (pdir / "pack.json").is_file():
        raise ValueError(f"Expected a single pack directory containing pack.json: {pdir}")

    pack_raw = _read_json(pdir / "pack.json")
    if not isinstance(pack_raw, dict):
        raise ValueError("pack.json must be a JSON object.")

    pack_id = str(pack_raw.get("id") or pdir.name)
    domains_list: list[dict[str, Any]] = []
    skills_list: list[dict[str, Any]] = []
    quizzes_list: list[dict[str, Any]] = []
    icons_map: dict[str, str] = {}

    domains_root = pdir / "domains"
    if domains_root.is_dir():
        for ddir in sorted(domains_root.iterdir()):
            if not ddir.is_dir() or ddir.name.startswith("."):
                continue
            dfile = ddir / "domain.json"
            if dfile.is_file():
                d_raw = _read_json(dfile)
                if not isinstance(d_raw, dict):
                    raise ValueError(f"{dfile} must be a JSON object.")
                domains_list.append(d_raw)

            qfile = ddir / "quiz.json"
            if qfile.is_file():
                q_raw = _read_json(qfile)
                if not isinstance(q_raw, dict):
                    raise ValueError(f"{qfile} must be a JSON object.")
                quizzes_list.append(q_raw)

            sdir = ddir / "skills"
            if sdir.is_dir():
                for sfile in sorted(sdir.glob("*.json")):
                    if sfile.name.startswith("."):
                        continue
                    s_raw = _read_json(sfile)
                    if not isinstance(s_raw, dict):
                        raise ValueError(f"{sfile} must be a JSON object.")
                    skills_list.append(s_raw)

    icons_root = pdir / "icons"
    if icons_root.is_dir():
        for ifile in sorted(icons_root.glob("*.svg")):
            if ifile.name.startswith(".") or not ifile.is_file():
                continue
            icon_key = ifile.stem.strip().lower()
            svg_text = ifile.read_text(encoding="utf-8")
            validate_svg_icon_text(svg_text, label=ifile.name)
            icons_map[icon_key] = svg_text

    # Sort deterministically for clean diffs
    domains_list.sort(key=lambda d: (d.get("ring", 999), d.get("order", 999), str(d.get("id", ""))))
    skills_list.sort(key=lambda s: (str(s.get("domain_id", "")), s.get("order", 999), str(s.get("id", ""))))
    quizzes_list.sort(key=lambda q: str(q.get("domain_id", "")))

    if scope == "individual" and owner_user_id is None and (validate or strict):
        raise ValueError("owner_user_id is required when exporting with --scope individual and --validate/--strict.")

    if validate or strict:
        dup_errors: list[str] = []
        domains_map: dict[str, dict[str, Any]] = {}
        for i, d in enumerate(domains_list):
            did = str(d.get("id", f"idx-{i}"))
            if did in domains_map:
                dup_errors.append(f"Duplicate domain id '{did}' in pack directory.")
            domains_map[did] = {**d, "pack_id": pack_id}

        skills_map: dict[str, dict[str, Any]] = {}
        for i, s in enumerate(skills_list):
            sid = str(s.get("id", f"idx-{i}"))
            if sid in skills_map:
                dup_errors.append(f"Duplicate skill id '{sid}' in pack directory.")
            skills_map[sid] = {**s, "pack_id": pack_id}

        quizzes_map: dict[str, dict[str, Any]] = {}
        for i, q in enumerate(quizzes_list):
            qdid = str(q.get("domain_id", f"idx-{i}"))
            if qdid in quizzes_map:
                dup_errors.append(f"Duplicate quiz for domain_id '{qdid}' in pack directory.")
            quizzes_map[qdid] = {**q, "pack_id": pack_id}

        # Scope-specific parity checks matching lc_engine/db_packs.py
        if scope == "individual":
            expected_prefix = f"ind-u{owner_user_id}-" if owner_user_id is not None else "ind-"
            if not pack_id.startswith(expected_prefix):
                dup_errors.append(
                    f"Individual-scope pack id '{pack_id}' must start with '{expected_prefix}'."
                )
            for did in sorted(domains_map):
                if not did.startswith("ind-"):
                    dup_errors.append(
                        f"Individual-scope domain id '{did}' must start with 'ind-'."
                    )
            for sid, sk in sorted(skills_map.items()):
                if not sid.startswith("ind-"):
                    dup_errors.append(
                        f"Individual-scope skill id '{sid}' must start with 'ind-'."
                    )
                if sk.get("peer_mentorable") is not False:
                    dup_errors.append(
                        f"Individual-scope skill '{sid}' must explicitly set 'peer_mentorable': false."
                    )
            for qdid in sorted(quizzes_map):
                if not qdid.startswith("ind-"):
                    dup_errors.append(
                        f"Individual-scope quiz domain_id '{qdid}' must start with 'ind-'."
                    )
        else:
            if pack_id.startswith("ind-") or pack_id == "local-custom":
                dup_errors.append(
                    f"Shared pack id '{pack_id}' cannot use reserved 'ind-' prefix or 'local-custom'."
                )
            for did in sorted(domains_map):
                if did.startswith("ind-"):
                    dup_errors.append(f"Shared domain id '{did}' cannot start with reserved 'ind-' prefix.")
            for sid in sorted(skills_map):
                if sid.startswith("ind-"):
                    dup_errors.append(f"Shared skill id '{sid}' cannot start with reserved 'ind-' prefix.")

        catalog = {
            "packs": {pack_id: dict(pack_raw)},
            "domains": domains_map,
            "skills": skills_map,
            "quizzes": quizzes_map,
            "icons": dict(icons_map),
            "load_errors": dup_errors,
        }
        errors = validate_catalog(catalog, strict=strict, internal_hosts=internal_hosts)
        if errors:
            raise ValueError("Pack validation failed:\n" + "\n".join(f"  - {e}" for e in errors))

    payload: dict[str, Any] = {
        "scope": scope,
        "bundle": {
            "pack": pack_raw,
            "domains": domains_list,
            "skills": skills_list,
            "quizzes": quizzes_list,
            "icons": icons_map,
        },
    }
    if owner_user_id is not None:
        payload["owner_user_id"] = owner_user_id

    return payload


def main(argv: Optional[list[str]] = None) -> int:
    parser = argparse.ArgumentParser(
        description="Export a WorkCurriculum pack directory as a JSON bundle for POST /api/curricula/import."
    )
    parser.add_argument("pack_dir", type=Path, help="Path to a single pack directory containing pack.json.")
    parser.add_argument(
        "-o",
        "--output",
        type=Path,
        default=None,
        help="Output JSON file path (prints to stdout when omitted).",
    )
    parser.add_argument(
        "--scope",
        choices=VALID_SCOPES,
        default="shared_db",
        help="Target curriculum scope in WorkCurriculum (default: shared_db).",
    )
    parser.add_argument(
        "--owner-user-id",
        type=int,
        default=None,
        help="Optional target user ID when exporting an individual-scope track.",
    )
    parser.add_argument(
        "--validate",
        action="store_true",
        help="Run pack validation before exporting.",
    )
    parser.add_argument(
        "--strict",
        action="store_true",
        help="Run strict workplace validation + Method I linting before exporting (implies --validate).",
    )
    parser.add_argument(
        "--internal-hosts",
        type=str,
        default=None,
        help="Optional comma-separated host allowlist for internal/runbook/sandbox resource URLs.",
    )
    args = parser.parse_args(argv)

    raw_hosts = args.internal_hosts if args.internal_hosts is not None else os.environ.get("WC_INTERNAL_RESOURCE_HOSTS", "")
    internal_hosts = _parse_internal_hosts(raw_hosts)

    try:
        payload = build_import_payload(
            args.pack_dir,
            scope=args.scope,
            owner_user_id=args.owner_user_id,
            validate=args.validate,
            strict=args.strict,
            internal_hosts=internal_hosts,
        )
    except (OSError, json.JSONDecodeError, ValueError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1

    rendered = json.dumps(payload, indent=2, ensure_ascii=False) + "\n"
    if args.output is not None:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(rendered, encoding="utf-8")
        print(
            f"Exported bundle ({len(payload['bundle']['domains'])} domain(s), "
            f"{len(payload['bundle']['skills'])} skill(s), "
            f"{len(payload['bundle']['quizzes'])} quiz(zes), "
            f"{len(payload['bundle']['icons'])} icon(s)) -> {args.output}"
        )
    else:
        sys.stdout.write(rendered)

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
