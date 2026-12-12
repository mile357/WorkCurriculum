"""Standalone unittest suite for WorkCurriculum Builder Kit.

Runnable from inside `builder/` (`python3 -m unittest discover -s tests -v`)
or from the parent repo root (`python3 -m unittest discover -s builder/tests -v`).
Has ZERO imports from `lc_engine` or parent directories.
"""

from __future__ import annotations

import contextlib
import copy
import io
import json
import sys
import tempfile
import unittest
from pathlib import Path

BUILDER_DIR = Path(__file__).resolve().parent.parent
if str(BUILDER_DIR) not in sys.path:
    sys.path.insert(0, str(BUILDER_DIR))

import export_bundle  # noqa: E402
import validate  # noqa: E402

EXAMPLE_PACK_DIR = BUILDER_DIR / "examples" / "incident-response-starter"
TEMPLATES_DIR = BUILDER_DIR / "templates"
SCHEMAS_DIR = BUILDER_DIR / "schemas"


class TestBuilderStandalone(unittest.TestCase):
    def test_starter_example_pack_passes_strict_validation(self) -> None:
        report = validate.validate_pack(EXAMPLE_PACK_DIR, strict=True)
        self.assertTrue(
            report["ok"],
            "Starter example pack failed strict validation:\n" + "\n".join(report["errors"]),
        )
        self.assertEqual(report["summary"]["packs"], 1)
        self.assertEqual(report["summary"]["domains"], 1)
        self.assertEqual(report["summary"]["skills"], 3)
        self.assertEqual(report["summary"]["quizzes"], 1)
        self.assertEqual(report["summary"]["icons"], 1)
        self.assertEqual(report["summary"]["day1_roots"], 1)

    def test_cli_validate_strict_and_json_output(self) -> None:
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            exit_code = validate.main([str(EXAMPLE_PACK_DIR), "--strict", "--json"])
        self.assertEqual(exit_code, 0)
        parsed = json.loads(buf.getvalue())
        self.assertTrue(parsed["ok"])
        self.assertEqual(parsed["errors"], [])

    def test_schemas_and_templates_are_valid_json(self) -> None:
        for folder in (SCHEMAS_DIR, TEMPLATES_DIR):
            files = sorted(folder.glob("*.json"))
            self.assertGreater(len(files), 0, f"Expected JSON files in {folder}")
            for path in files:
                with path.open("r", encoding="utf-8") as fh:
                    data = json.load(fh)
                self.assertIsInstance(data, dict, f"{path.name} must parse to a JSON object")

    def test_export_bundle_produces_import_api_shape(self) -> None:
        payload = export_bundle.build_import_payload(
            EXAMPLE_PACK_DIR,
            scope="shared_db",
            validate=True,
            strict=True,
        )
        self.assertEqual(payload["scope"], "shared_db")
        self.assertNotIn("owner_user_id", payload)
        bundle = payload["bundle"]
        self.assertEqual(set(bundle.keys()), {"pack", "domains", "skills", "quizzes", "icons"})
        self.assertEqual(bundle["pack"]["id"], "incident-response-starter")
        self.assertEqual(len(bundle["domains"]), 1)
        self.assertEqual(len(bundle["skills"]), 3)
        self.assertEqual(len(bundle["quizzes"]), 1)
        self.assertIn("incident-triage", bundle["icons"])
        self.assertIn("<svg", bundle["icons"]["incident-triage"])

    def test_export_bundle_cli_writes_individual_scope_file(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            out_path = Path(tmp) / "bundle.json"
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                rc = export_bundle.main(
                    [
                        str(EXAMPLE_PACK_DIR),
                        "--scope",
                        "individual",
                        "--owner-user-id",
                        "7",
                        "--strict",
                        "-o",
                        str(out_path),
                    ]
                )
            self.assertEqual(rc, 0)
            written = json.loads(out_path.read_text(encoding="utf-8"))
            self.assertEqual(written["scope"], "individual")
            self.assertEqual(written["owner_user_id"], 7)
            self.assertEqual(written["bundle"]["pack"]["id"], "incident-response-starter")

    def test_dag_cycle_and_day1_habit_root_rejected(self) -> None:
        base_catalog = validate.load_pack_dir(EXAMPLE_PACK_DIR)

        # Day-1 Ring 1 habit root rejected
        cat = copy.deepcopy(base_catalog)
        cat["skills"]["incident-triage.severity-classification"]["skill_type"] = "habit"
        errs = validate.validate_catalog(cat, strict=True)
        self.assertTrue(any("cannot have skill_type='habit'" in e for e in errs), errs)

        # Cycle rejected
        cat = copy.deepcopy(base_catalog)
        cat["skills"]["incident-triage.severity-classification"]["unlock_rules"] = {
            "all_of": [{"type": "skill_min", "skill_id": "incident-triage.initial-alert-triage", "min_level": 2.0}]
        }
        errs = validate.validate_catalog(cat, strict=True)
        self.assertTrue(any("cycle detected" in e for e in errs), errs)

    def test_svg_safety_rejects_xss_and_allows_clean_vectors(self) -> None:
        good_svg = (
            '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24">'
            '<path d="M4 12h16" /><circle cx="12" cy="12" r="4" /></svg>'
        )
        validate.validate_svg_icon_text(good_svg, label="good.svg")

        bad_svgs = [
            '<svg viewBox="0 0 24 24"><script>alert(1)</script><path d="M0 0h10"/></svg>',
            '<svg viewBox="0 0 24 24" onload="alert(1)"><path d="M0 0h10"/></svg>',
            '<svg viewBox="0 0 24 24"><foreignObject></foreignObject><path d="M0 0h10"/></svg>',
            '<svg viewBox="0 0 24 24"><use href="#x"/><path d="M0 0h10"/></svg>',
            '<!DOCTYPE svg [<!ENTITY xxe "bad">]><svg viewBox="0 0 24 24"><path d="M0 0h10"/></svg>',
        ]
        for bad in bad_svgs:
            with self.assertRaises(ValueError):
                validate.validate_svg_icon_text(bad, label="bad.svg")

    def test_method_i_linter_and_epa_structural_guards(self) -> None:
        base_catalog = validate.load_pack_dir(EXAMPLE_PACK_DIR)
        self.assertEqual(validate.validate_catalog(base_catalog, strict=True), [])

        # 1. Missing work_context on work_activity
        cat = copy.deepcopy(base_catalog)
        cat["skills"]["incident-triage.initial-alert-triage"]["work_context"] = []
        errs = validate.validate_catalog(cat, strict=True)
        self.assertTrue(any("work_context" in e for e in errs), errs)

        # 2. Hardcoded Jira ticket ID & due date in work_context
        cat = copy.deepcopy(base_catalog)
        cat["skills"]["incident-triage.initial-alert-triage"]["work_context"] = [
            "Resolve JIRA-4821 due 2026-12-31 before sprint end"
        ]
        errs = validate.validate_catalog(cat, strict=True)
        self.assertTrue(any("ticket ID" in e for e in errs), errs)
        self.assertTrue(any("due date" in e.lower() for e in errs), errs)

        # 3. Unbounded 3.0 vehicle on work_activity
        cat = copy.deepcopy(base_catalog)
        cat["skills"]["incident-triage.initial-alert-triage"]["scale"]["3.0"]["criteria"][0] = (
            "Maintains zero escalations for 6 months at all times."
        )
        errs = validate.validate_catalog(cat, strict=True)
        self.assertTrue(any("Bounded-Vehicle" in e for e in errs), errs)

        # 4. Compliance / HR PIP / Gamification phrases
        cat = copy.deepcopy(base_catalog)
        cat["skills"]["incident-triage.severity-classification"]["scale"]["3.0"]["criteria"] = [
            "Responds cheerfully accepts pages without reminders and without pushback.",
            "Avoids a PIP during performance review while earning 150 XP on the leaderboard.",
        ]
        errs = validate.validate_catalog(cat, strict=True)
        joined = "\n".join(errs)
        self.assertIn("without reminders", joined)
        self.assertIn("without pushback", joined)
        self.assertIn("PIP", joined)
        self.assertIn("performance review", joined)
        self.assertIn("XP", joined)
        self.assertIn("leaderboard", joined)

        # 5. ind-* skill with peer_mentorable=True must fail
        cat = copy.deepcopy(base_catalog)
        ind_skill = copy.deepcopy(cat["skills"]["incident-triage.severity-classification"])
        ind_skill["id"] = "ind-incident-triage.custom-focus"
        ind_skill["peer_mentorable"] = True
        cat["skills"]["ind-incident-triage.custom-focus"] = ind_skill
        errs = validate.validate_catalog(cat, strict=True)
        self.assertTrue(any("peer_mentorable" in e for e in errs), errs)

    def test_resource_url_and_internal_host_allowlist(self) -> None:
        base_catalog = validate.load_pack_dir(EXAMPLE_PACK_DIR)

        # Non-https URL rejected
        cat = copy.deepcopy(base_catalog)
        cat["skills"]["incident-triage.severity-classification"]["resources"][0]["url"] = "http://example.com/guide"
        errs = validate.validate_catalog(cat, strict=True)
        self.assertTrue(any("https://" in e for e in errs), errs)

        # Internal host allowlist check
        cat = copy.deepcopy(base_catalog)
        cat["skills"]["incident-triage.severity-classification"]["resources"][1]["url"] = "https://wiki.evil.test/doc"
        errs = validate.validate_catalog(cat, strict=True, internal_hosts={"wiki.corp.local", "*.internal.corp"})
        self.assertTrue(any("WC_INTERNAL_RESOURCE_HOSTS" in e for e in errs), errs)

        cat["skills"]["incident-triage.severity-classification"]["resources"][1]["url"] = "https://docs.internal.corp/doc"
        errs = validate.validate_catalog(cat, strict=True, internal_hosts={"wiki.corp.local", "*.internal.corp"})
        self.assertEqual(errs, [])

    def test_partial_coverage_false_requires_all_skills(self) -> None:
        cat = validate.load_pack_dir(EXAMPLE_PACK_DIR)
        cat["quizzes"]["incident-triage"]["partial_coverage"] = False
        errs = validate.validate_catalog(cat, strict=True)
        self.assertTrue(any("cover 100%" in e for e in errs), errs)

    def test_svg_group_depth_and_url_and_work_context_parity(self) -> None:
        # 1. SVG <g> nesting depth capped at 32
        svg_32 = "<svg viewBox='0 0 24 24'>" + ("<g>" * 32) + "<path d='M0 0h10'/>" + ("</g>" * 32) + "</svg>"
        validate.validate_svg_icon_text(svg_32, label="ok32.svg")
        svg_33 = "<svg viewBox='0 0 24 24'>" + ("<g>" * 33) + "<path d='M0 0h10'/>" + ("</g>" * 33) + "</svg>"
        with self.assertRaises(ValueError) as ctx_svg:
            validate.validate_svg_icon_text(svg_33, label="dos33.svg")
        self.assertIn("SVG group nesting exceeds maximum depth.", str(ctx_svg.exception))

        # 2. Resource URL userinfo & control chars rejected
        base_catalog = validate.load_pack_dir(EXAMPLE_PACK_DIR)
        for bad_url in (
            "https://user:pass@docs.example.org/doc",
            "https://user@docs.example.org/doc",
            "https://docs.example.org/doc\n",
            "https://docs.example.org/doc\x00",
        ):
            cat = copy.deepcopy(base_catalog)
            cat["skills"]["incident-triage.severity-classification"]["resources"][0]["url"] = bad_url
            errs = validate.validate_catalog(cat, strict=True)
            self.assertTrue(any("'url'" in e for e in errs), f"Expected rejection for {bad_url!r}: {errs}")

        # 3. Internal host allowlist enforced on ALL THREE: internal, runbook, sandbox; '*.' rejected; trailing dots normalized
        self.assertFalse(validate._host_allowed("evil.example", {"*."}))
        self.assertTrue(validate._host_allowed("wiki.corp.example.", {"*.corp.example."}))
        for rtype in ("internal", "runbook", "sandbox"):
            cat = copy.deepcopy(base_catalog)
            res = dict(cat["skills"]["incident-triage.severity-classification"]["resources"][1])
            res["type"] = rtype
            res["url"] = "https://untrusted.evil.test/page"
            cat["skills"]["incident-triage.severity-classification"]["resources"][1] = res
            errs = validate.validate_catalog(cat, strict=True, internal_hosts={"*.corp.example"})
            self.assertTrue(
                any("WC_INTERNAL_RESOURCE_HOSTS" in e for e in errs),
                f"Expected host allowlist rejection for type={rtype!r}: {errs}",
            )

        # 4. work_context max 20 items & max 240 chars per item
        cat_many = copy.deepcopy(base_catalog)
        cat_many["skills"]["incident-triage.initial-alert-triage"]["work_context"] = [
            f"Valid swappable context item {i}" for i in range(21)
        ]
        errs_many = validate.validate_catalog(cat_many, strict=True)
        self.assertTrue(any("exceeds maximum of 20 items" in e for e in errs_many), errs_many)

        cat_long = copy.deepcopy(base_catalog)
        cat_long["skills"]["incident-triage.initial-alert-triage"]["work_context"] = ["x" * 241]
        errs_long = validate.validate_catalog(cat_long, strict=True)
        self.assertTrue(any("exceeds maximum length of 240 characters" in e for e in errs_long), errs_long)


if __name__ == "__main__":
    unittest.main()
