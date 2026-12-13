"""Deterministic UI Journey, Live JS/DOM Contract & Companion Parity Test Suite.

Exercises real frontend ES module code under `public/` against live backend payloads
from `lc_engine` and `builder/export_bundle.py` using Python 3 stdlib + macOS
JavaScriptCore (`jsc`, gracefully skipped on platforms without `jsc`), plus
cross-platform static CSP, ES-module import/export graph, asset-version parity,
and `builder/validate.py` <-> `lc_engine/graph.py` companion parity checks.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from lc_engine import db, db_packs, graph, icons, ledger, org
from lc_engine.identity import local

ROOT_DIR = Path(__file__).resolve().parent.parent
PUBLIC_DIR = ROOT_DIR / "public"
BUILDER_DIR = ROOT_DIR / "builder"
STARTER_PACK_DIR = BUILDER_DIR / "examples" / "incident-response-starter"

JSC_CANDIDATES = (
    "/System/Library/Frameworks/JavaScriptCore.framework/Versions/A/Helpers/jsc",
    shutil.which("jsc") or "",
)
JSC_BIN = next((p for p in JSC_CANDIDATES if p and Path(p).is_file()), "")


def _run_jsc(script: str) -> str:
    proc = subprocess.run(
        [JSC_BIN, "-e", script],
        cwd=str(ROOT_DIR),
        capture_output=True,
        text=True,
        timeout=15,
    )
    if proc.returncode != 0:
        raise AssertionError(f"jsc exited {proc.returncode}:\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}")
    return proc.stdout.strip()


def _extract_js_function(source: str, func_name: str) -> str:
    """Extract a top-level `function <name>(...) { ... }` block by balanced braces."""
    m = re.search(rf"(?:export\s+)?function\s+{re.escape(func_name)}\s*\(", source)
    if not m:
        raise AssertionError(f"Function {func_name!r} not found")
    start = m.start()
    brace_start = source.index("{", m.end())
    depth = 0
    in_str = None
    escaped = False
    for idx in range(brace_start, len(source)):
        ch = source[idx]
        if in_str:
            if escaped:
                escaped = False
            elif ch == "\\":
                escaped = True
            elif ch == in_str:
                in_str = None
            continue
        if ch in ("'", '"', "`"):
            in_str = ch
        elif ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth == 0:
                block = source[start : idx + 1]
                return re.sub(r"^export\s+", "", block)
    raise AssertionError(f"Unbalanced braces extracting {func_name!r}")


class TestUiStaticAndModuleGraph(unittest.TestCase):
    def test_asset_version_parity_strict_csp_and_es_module_graph(self) -> None:
        theme_engine = (PUBLIC_DIR / "theme-engine.js").read_text(encoding="utf-8")
        m_ver = re.search(r'ASSET_VERSION\s*=\s*"(\d+)"', theme_engine)
        self.assertIsNotNone(m_ver, "ASSET_VERSION missing from public/theme-engine.js")
        ver = m_ver.group(1)

        import_re = re.compile(r"""(?:from|import)\s+["'](\.[^"']+)["']""")
        ver_re = re.compile(r"\?v=(\d+)")

        for path in sorted(PUBLIC_DIR.rglob("*")):
            if not path.is_file():
                continue
            rel = path.relative_to(PUBLIC_DIR)
            if path.suffix in (".html", ".js", ".webmanifest"):
                text = path.read_text(encoding="utf-8")
                # 1. Every ?v=N must match ASSET_VERSION
                for found in ver_re.findall(text):
                    self.assertEqual(
                        found,
                        ver,
                        f"Stale ?v={found} (expected ?v={ver}) in public/{rel}",
                    )
                # 2. Strict CSP: zero inline <script> blocks or inline HTML event attrs
                if path.suffix == ".html":
                    self.assertEqual(
                        re.findall(r"<script(?![^>]*\bsrc=)[^>]*>", text, re.I),
                        [],
                        f"Inline <script> found in public/{rel}",
                    )
                    self.assertEqual(
                        re.findall(r"\bon[a-z]+\s*=", text, re.I),
                        [],
                        f"Inline event attribute found in public/{rel}",
                    )
                elif path.suffix == ".js":
                    if path.name != "print.js":
                        # Only empty-string clear (`innerHTML = ""`) is permitted outside print.js
                        unsafe_inner = re.findall(r'\.innerHTML\s*=\s*([^\s;][^\n;]*)', text)
                        unsafe_inner = [v for v in unsafe_inner if v.strip() not in ('""', "''")]
                        self.assertEqual(unsafe_inner, [], f"Non-empty innerHTML forbidden in public/{rel}")
                    # 3. Every relative ES module import must exist and carry ?v=ASSET_VERSION
                    for imp in import_re.findall(text):
                        self.assertIn(f"?v={ver}", imp, f"Missing ?v={ver} on import {imp!r} in public/{rel}")
                        target_rel = imp.split("?", 1)[0]
                        target = (path.parent / target_rel).resolve()
                        self.assertTrue(
                            target.is_file(),
                            f"Broken ES module import {imp!r} in public/{rel}",
                        )
            elif path.suffix == ".css":
                css = path.read_text(encoding="utf-8")
                self.assertEqual(css.count("{"), css.count("}"), f"Unbalanced CSS braces in public/{rel}")


class TestCompanionBuilderParity(unittest.TestCase):
    """Ensure standalone builder/validate.py stays strictly aligned with lc_engine/graph.py & icons.py."""

    def test_url_userinfo_control_chars_internal_hosts_work_context_and_svg_depth_parity(self) -> None:
        sys.path.insert(0, str(BUILDER_DIR))
        try:
            import validate as bval  # type: ignore[import-not-found]
        finally:
            sys.path.pop(0)

        # 1. URLs with userinfo or ASCII control characters rejected by BOTH validators
        for bad_url in (
            "https://user:pass@corp.example/runbook",
            "https://corp.example/doc\x01bad",
            "http://corp.example/insecure",
            "javascript:alert(1)",
        ):
            res_item = {
                "title": "Doc",
                "type": "guide",
                "author_or_source": "Ops",
                "experience_level": "practitioner",
                "covers_levels": ["2.0"],
                "duration_or_scope": "5 min",
                "notes": "Test",
                "url": bad_url,
            }
            eng_errs = graph.validate_skill_resources([res_item], "test.skill")
            bld_errs = bval.validate_resources([res_item], "test.skill")
            self.assertTrue(eng_errs, f"lc_engine accepted bad URL: {bad_url!r}")
            self.assertTrue(bld_errs, f"builder accepted bad URL: {bad_url!r}")

        # 2. WC_INTERNAL_RESOURCE_HOSTS enforced identically on internal, runbook, AND sandbox
        hosts = {"*.corp.local", "wiki.internal"}
        with mock.patch.dict(os.environ, {"WC_INTERNAL_RESOURCE_HOSTS": "*.corp.local,wiki.internal"}):
            for rtype in ("internal", "runbook", "sandbox"):
                bad_res = {
                    "title": "Internal",
                    "type": rtype,
                    "author_or_source": "Ops",
                    "experience_level": "practitioner",
                    "covers_levels": ["2.0"],
                    "duration_or_scope": "5 min",
                    "notes": "Test",
                    "url": "https://evil-corp.local/doc",
                }
                good_res = dict(bad_res, url="https://docs.corp.local/doc")
                self.assertTrue(graph.validate_skill_resources([bad_res], "s"))
                self.assertTrue(bval.validate_resources([bad_res], "s", internal_hosts=hosts))
                self.assertEqual(graph.validate_skill_resources([good_res], "s"), [])
                self.assertEqual(bval.validate_resources([good_res], "s", internal_hosts=hosts), [])

        # 3. work_context limits (max 20 items, max 240 chars) match in both
        too_many = [f"Context {i}" for i in range(21)]
        too_long = ["x" * 241]
        self.assertTrue(graph.validate_work_context(too_many, "s"))
        self.assertTrue(graph.validate_work_context(too_long, "s"))
        sample_scale = {
            "2.0": {"label": "Foundations", "criteria": ["Explains basics."]},
            "3.0": {"label": "Entrusted", "criteria": ["Runs weekly drill."]},
            "4.0": {"label": "Advanced (Complete at least one)", "criteria": ["Mentors peers."]},
        }
        for bad_wc in (too_many, too_long):
            mini_cat = {
                "packs": {"p1": {"id": "p1", "name": "P1", "version": "1.0.0"}},
                "domains": {"d1": {"id": "d1", "pack_id": "p1", "name": "D1", "short_name": "D1", "ring": 1, "order": 1, "description": "D1"}},
                "skills": {"d1.s1": {"id": "d1.s1", "domain_id": "d1", "pack_id": "p1", "name": "S1", "summary": "S1", "order": 1, "skill_type": "work_activity", "work_context": bad_wc, "scale": sample_scale}},
                "quizzes": {},
            }
            self.assertTrue(bval.validate_catalog(mini_cat, strict=False))

        # 4. Deep SVG <g> nesting rejected cleanly without RecursionError in both
        deep_svg = '<svg viewBox="0 0 24 24">' + ("<g>" * 60) + '<path d="M0 0h1"/>' + ("</g>" * 60) + "</svg>"
        with self.assertRaises(ValueError):
            icons.parse_svg_icon_text(deep_svg)
        with self.assertRaises(ValueError):
            bval.validate_svg_icon_text(deep_svg, "deep.svg")


@unittest.skipUnless(JSC_BIN, "JavaScriptCore (jsc) not available on this platform")
class TestUiDay1JourneysLiveContracts(unittest.TestCase):
    """Execute real frontend JS helpers against live backend payloads for Day-1 user journeys."""

    def test_all_public_js_files_pass_jsc_syntax_check(self) -> None:
        js_files = sorted(PUBLIC_DIR.rglob("*.js"))
        self.assertGreater(len(js_files), 15)
        lines = []
        for f in js_files:
            rel = str(f.relative_to(ROOT_DIR))
            if f.name == "theme-boot.js":
                lines.append(f'checkSyntax({json.dumps(rel)});')
            else:
                lines.append(f'checkModuleSyntax(read({json.dumps(rel)}));')
        lines.append('print("SYNTAX_OK");')
        self.assertEqual(_run_jsc("\n".join(lines)), "SYNTAX_OK")

    def test_journey_1_totp_qr_svg_renders_exact_modules_from_live_backend(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            conn = db.init_db(db.get_connection(Path(td) / "ui_qr.db"))
            try:
                user = org.create_user(
                    conn,
                    display_name="Alex Ops",
                    email="alex@corp.example",
                    username="alex.ops",
                    password="correct horse battery staple",
                )
                setup = local.begin_totp_setup(conn, user["id"])
            finally:
                conn.close()

        flyout_src = (PUBLIC_DIR / "js" / "settings-flyout.js").read_text(encoding="utf-8")
        fn_src = _extract_js_function(flyout_src, "buildTotpQrSvg")
        expected_dark = sum(row.count("1") for row in setup["qr_rows"])
        n = len(setup["qr_rows"])

        harness = f"""
        const created = [];
        globalThis.document = {{
          createElementNS(ns, tag) {{
            const node = {{ ns, tag, attrs: {{}}, children: [], setAttribute(k, v) {{ this.attrs[k] = String(v); }}, appendChild(c) {{ this.children.push(c); }} }};
            created.push(node);
            return node;
          }}
        }};
        {fn_src}
        const rows = {json.dumps(setup["qr_rows"])};
        const svg = buildTotpQrSvg(rows);
        if (!svg) throw new Error("SVG was null");
        if (svg.attrs.viewBox !== "0 0 {n + 8} {n + 8}") throw new Error("Bad viewBox: " + svg.attrs.viewBox);
        if (svg.attrs.role !== "img") throw new Error("Missing role=img");
        const rect = svg.children.find(c => c.tag === "rect");
        const path = svg.children.find(c => c.tag === "path");
        if (!rect || rect.attrs.fill !== "#ffffff") throw new Error("Missing white quiet-zone rect");
        if (!path || path.attrs.fill !== "#111111") throw new Error("Missing dark QR path");
        // Sum horizontal run lengths from path d="M<x> <y>h<run>v1h-<run>z" and verify exact dark module count!
        let darkTotal = 0;
        const re = /M(\\d+) (\\d+)h(\\d+)v1h-(\\d+)z/g;
        let m;
        while ((m = re.exec(path.attrs.d)) !== null) {{
          if (m[3] !== m[4]) throw new Error("Mismatched run length");
          darkTotal += Number(m[3]);
        }}
        if (darkTotal !== {expected_dark}) throw new Error("Dark module count mismatch: " + darkTotal + " != {expected_dark}");
        print("QR_UI_OK");
        """
        self.assertEqual(_run_jsc(harness), "QR_UI_OK")

    def test_journey_2_builder_export_unwraps_in_ui_and_imports_cleanly(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            bundle_path = Path(td) / "starter-bundle.json"
            proc = subprocess.run(
                [
                    sys.executable,
                    str(BUILDER_DIR / "export_bundle.py"),
                    str(STARTER_PACK_DIR),
                    "--scope",
                    "shared_db",
                    "--strict",
                    "-o",
                    str(bundle_path),
                ],
                capture_output=True,
                text=True,
                check=True,
            )
            self.assertEqual(proc.returncode, 0)
            exported_raw = bundle_path.read_text(encoding="utf-8")

            packs_panel_src = (PUBLIC_DIR / "js" / "guide" / "guide-packs-panel.js").read_text(encoding="utf-8")
            norm_fn = _extract_js_function(packs_panel_src, "normalizeImportedBundle")
            fmt_fn = _extract_js_function(packs_panel_src, "formatBundlePreviewLines")

            unwrapped_json = _run_jsc(
                f"""
                {norm_fn}
                const parsed = JSON.parse({json.dumps(exported_raw)});
                const out = normalizeImportedBundle(parsed);
                if (!out.bundle || !out.bundle.pack || !Array.isArray(out.bundle.skills)) {{
                  throw new Error("Envelope failed to unwrap");
                }}
                print(JSON.stringify(out));
                """
            )
            unwrapped = json.loads(unwrapped_json)
            self.assertTrue(unwrapped["isEnvelope"])
            self.assertEqual(unwrapped["scope"], "shared_db")

            conn = db.init_db(db.get_connection(Path(td) / "import.db"))
            try:
                admin = org.create_user(conn, "Admin", is_super_admin=True)
                preview = db_packs.validate_and_import_bundle(
                    conn,
                    admin,
                    {
                        "scope": unwrapped["scope"],
                        "assign_to": "org",
                        "commit": False,
                        "bundle": unwrapped["bundle"],
                    },
                )
                self.assertTrue(preview["valid"], preview["errors"])
                self.assertFalse(preview["committed"])

                committed = db_packs.validate_and_import_bundle(
                    conn,
                    admin,
                    {
                        "scope": unwrapped["scope"],
                        "assign_to": "org",
                        "commit": True,
                        "bundle": unwrapped["bundle"],
                    },
                )
                self.assertTrue(committed["committed"])
                self.assertEqual(committed["revision"], 1)

                # Update preview -> verify UI formatBundlePreviewLines shows "Rev 1 -> Rev 2"
                upd_preview = db_packs.validate_and_import_bundle(
                    conn,
                    admin,
                    {
                        "scope": unwrapped["scope"],
                        "assign_to": "org",
                        "commit": False,
                        "bundle": unwrapped["bundle"],
                    },
                )
                lines_json = _run_jsc(
                    f"""
                    {fmt_fn}
                    const lines = formatBundlePreviewLines({json.dumps(upd_preview)});
                    print(JSON.stringify(lines));
                    """
                )
                lines = json.loads(lines_json)
                self.assertTrue(any("Rev 1" in ln and "Rev 2" in ln for ln in lines), lines)
            finally:
                conn.close()

    def test_journey_3_epa_work_activity_individual_track_and_print_xss_safety(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            conn = db.init_db(db.get_connection(Path(td) / "epa.db"))
            try:
                mgr = org.create_user(conn, "Manager One", is_super_admin=True)
                emp = org.create_user(conn, "Sam <script>alert(1)</script>", manager_id=mgr["id"])
                pack = db_packs.create_db_pack(
                    conn,
                    mgr,
                    {
                        "pack_id": f"ind-u{emp['id']}-ops",
                        "scope": "individual",
                        "owner_user_id": emp["id"],
                        "name": "Sam Ops Track",
                    },
                )
                dom_id = f"ind-u{emp['id']}-triage"
                r1 = db_packs.upsert_db_pack_entity(
                    conn,
                    mgr,
                    pack["pack_id"],
                    "domain",
                    dom_id,
                    {"name": "Ops Triage", "short_name": "Triage", "ring": 1, "order": 1, "description": "Triage"},
                    expected_revision=pack["revision"],
                )
                sid = f"{dom_id}.oncall-handoff"
                db_packs.upsert_db_pack_entity(
                    conn,
                    mgr,
                    pack["pack_id"],
                    "skill",
                    sid,
                    {
                        "domain_id": dom_id,
                        "name": "On-Call Handoff",
                        "summary": "Run shift handoffs cleanly.",
                        "order": 1,
                        "skill_type": "work_activity",
                        "work_context": ["Run weekly rotation <img src=x onerror=alert(1)>"],
                        "scale": {
                            "2.0": {"label": "Foundations", "criteria": ["Explains escalation tiers."]},
                            "3.0": {"label": "Entrusted", "criteria": ["Runs a 1-week handoff cycle cleanly."]},
                            "4.0": {"label": "Advanced (Complete at least one)", "criteria": ["Improves handoff template."]},
                        },
                        "resources": [
                            {
                                "title": "Handoff Runbook",
                                "type": "runbook",
                                "author_or_source": "SRE",
                                "experience_level": "practitioner",
                                "covers_levels": ["2.0", "3.0"],
                                "duration_or_scope": "10 min",
                                "notes": "Internal SOP.",
                            }
                        ],
                    },
                    expected_revision=r1["revision"],
                )
                cat = db_packs.catalog_for(conn, emp["id"])
                ledger.grant_endorsement(conn, emp["id"], sid, 2.5, mgr["id"], cat)
                st = ledger.build_learner_state(conn, emp["id"], cat, viewer=emp)
                skill_25 = next(s for s in st["skills"] if s["id"] == sid)
                self.assertTrue(skill_25["work_context_active"])
                self.assertTrue(skill_25["is_individual"])
                self.assertFalse(skill_25["peer_mentorable"])

                ledger.grant_endorsement(conn, emp["id"], sid, 3.0, mgr["id"], cat)
                st3 = ledger.build_learner_state(conn, emp["id"], cat, viewer=emp)
                skill_30 = next(s for s in st3["skills"] if s["id"] == sid)
            finally:
                conn.close()

        const_src = (PUBLIC_DIR / "js" / "constants.js").read_text(encoding="utf-8")
        const_eval = re.sub(r"^\s*export\s+", "", const_src, flags=re.M)
        print_src = (PUBLIC_DIR / "print.js").read_text(encoding="utf-8")
        # Strip ES imports & exports so buildWorksheetBody executes directly in jsc harness
        print_eval = re.sub(r"^import\s+\{[\s\S]*?\}\s+from\s+[\"'][^\"']+[\"'];\s*", "", print_src, flags=re.M)
        print_eval = re.sub(r"^\s*export\s+", "", print_eval, flags=re.M)

        out = _run_jsc(
            f"""
            {const_eval}
            {print_eval}
            const sk25 = {json.dumps(skill_25)};
            const sk30 = {json.dumps(skill_30)};
            if (!isIndividualTrack(sk25)) throw new Error("isIndividualTrack false");
            if (formatSkillTierWord(sk25.skill_type, 2.5) !== "With review") throw new Error("Expected With review at 2.5");
            if (formatSkillTierWord(sk30.skill_type, 3.0) !== "Entrusted") throw new Error("Expected Entrusted at 3.0");
            const html = buildWorksheetBody(sk30, {{ name: "Ops Triage" }}, "Sam <script>alert(1)</script>");
            if (html.includes("<script>alert(1)</script>")) throw new Error("XSS unescaped learnerName!");
            if (html.includes("<img src=x onerror=alert(1)>")) throw new Error("XSS unescaped work_context!");
            if (!html.includes("Applied Work Contexts")) throw new Error("Missing Applied Work Contexts section");
            if (!html.includes("Private individual track")) throw new Error("Missing Private individual track badge");
            if (!html.includes("Manager sign-off only")) throw new Error("Missing Manager sign-off only notice");
            print("EPA_PRINT_OK");
            """
        )
        self.assertEqual(out, "EPA_PRINT_OK")

    def test_atlas_accents_meet_wcag_aa_contrast_on_light_and_dark_surfaces(self) -> None:
        te_src = (PUBLIC_DIR / "theme-engine.js").read_text(encoding="utf-8")
        # Strip ES exports so constants & contrast helpers evaluate directly in jsc
        te_eval = re.sub(r"^\s*export\s+", "", te_src, flags=re.M)
        out = _run_jsc(
            f"""
            globalThis.window = {{}};
            globalThis.document = {{ documentElement: {{ setAttribute() {{}}, style: {{ setProperty() {{}} }} }} }};
            globalThis.localStorage = {{ getItem() {{ return null; }}, setItem() {{}} }};
            {te_eval}
            const failures = [];
            for (const a of ATLAS_ACCENTS) {{
              const btnRatio = contrastRatio(a.hex, getContrastColor(a.hex));
              if (btnRatio < 4.5) failures.push(a.name + " button " + btnRatio.toFixed(2));
              for (const [label, surf] of [
                ["light canvas", "#F4F0E6"],
                ["light surface", "#FAF7F0"],
                ["dark canvas", "#0B111A"],
                ["dark surface", "#131C2A"],
              ]) {{
                const readable = ensureReadableOnSurface(a.hex, surf, 4.5);
                const r = contrastRatio(readable, surf);
                if (r < 4.5) failures.push(a.name + " " + label + " " + r.toFixed(2));
              }}
            }}
            if (failures.length) throw new Error("WCAG AA failures: " + failures.join(", "));
            print("CONTRAST_OK:" + ATLAS_ACCENTS.length);
            """
        )
        self.assertEqual(out, "CONTRAST_OK:7")


if __name__ == "__main__":
    unittest.main()
