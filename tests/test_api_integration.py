"""End-to-end HTTP integration tests against real ThreadingHTTPServer and real packs/ catalog."""

from __future__ import annotations

import http.client
import io
import json
import re
import shutil
import sqlite3
import tempfile
import threading
import unittest
import zipfile
from http.cookies import SimpleCookie
from pathlib import Path
from typing import Any, Dict, Optional, Tuple

import server
from lc_engine import auth, db

ROOT_DIR = Path(__file__).resolve().parent.parent
PUBLIC_DIR = ROOT_DIR / "public"
REAL_PACKS_DIR = ROOT_DIR / "packs"


class _HttpSession:
    """Minimal stdlib HTTP client preserving cookies and exposing headers/status."""

    def __init__(self, host: str, port: int) -> None:
        self.host = host
        self.port = port
        self.cookies: Dict[str, str] = {}

    def request(
        self,
        method: str,
        path: str,
        json_body: Optional[Dict[str, Any]] = None,
        raw_bytes: bool = False,
    ) -> Tuple[int, Dict[str, str], Any]:
        conn = http.client.HTTPConnection(self.host, self.port, timeout=10)
        headers: Dict[str, str] = {}
        if self.cookies:
            headers["Cookie"] = "; ".join(f"{k}={v}" for k, v in self.cookies.items())
        body_bytes: Optional[bytes] = None
        if json_body is not None:
            headers["Content-Type"] = "application/json"
            body_bytes = json.dumps(json_body).encode("utf-8")

        conn.request(method, path, body=body_bytes, headers=headers)
        resp = conn.getresponse()
        raw = resp.read()
        resp_headers = {k.lower(): v for k, v in resp.getheaders()}

        for hdr_key, hdr_val in resp.getheaders():
            if hdr_key.lower() == "set-cookie":
                sc = SimpleCookie()
                sc.load(hdr_val)
                for name, morsel in sc.items():
                    if morsel.value == "" or morsel["max-age"] == "0":
                        self.cookies.pop(name, None)
                    else:
                        self.cookies[name] = morsel.value

        conn.close()
        if raw_bytes:
            return resp.status, resp_headers, raw
        ctype = resp_headers.get("content-type", "")
        if "application/json" in ctype and raw:
            parsed = json.loads(raw.decode("utf-8"))
        else:
            parsed = raw.decode("utf-8", errors="replace")
        return resp.status, resp_headers, parsed


class TestApiIntegration(unittest.TestCase):
    def setUp(self) -> None:
        auth.reset_pin_rate_limits()
        self.tmpdir = tempfile.TemporaryDirectory()
        self.db_path = Path(self.tmpdir.name) / "api_test.db"
        self.conn = db.init_db(db.get_connection(self.db_path))
        self.httpd = server.LifeCurriculumServer(
            ("127.0.0.1", 0),
            server.LifeCurriculumHandler,
            conn=self.conn,
            public_dir=PUBLIC_DIR,
            packs_dir=REAL_PACKS_DIR,
        )
        self.port = self.httpd.server_address[1]
        self.thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)
        self.thread.start()

    def tearDown(self) -> None:
        self.httpd.shutdown()
        self.httpd.server_close()
        self.conn.close()
        self.tmpdir.cleanup()
        auth.reset_pin_rate_limits()

    def _client(self) -> _HttpSession:
        return _HttpSession("127.0.0.1", self.port)

    def test_csp_cache_control_asset_versions_and_themes(self) -> None:
        client = self._client()

        # Verify strict CSP and no-store on /
        status, hdrs, html = client.request("GET", "/")
        self.assertEqual(status, 200)
        csp = hdrs.get("content-security-policy", "")
        self.assertIn("script-src 'self'", csp)
        self.assertIn("default-src 'self'", csp)
        self.assertIn("object-src 'none'", csp)
        self.assertEqual(hdrs.get("cache-control"), "no-store")
        self.assertEqual(hdrs.get("x-content-type-options"), "nosniff")

        # Verify zero inline <script> or on*= handlers in index.html & print.js
        for rel in ("index.html", "print.js"):
            content = (PUBLIC_DIR / rel).read_text(encoding="utf-8")
            self.assertEqual(re.findall(r"<script(?![^>]*\bsrc=)[^>]*>", content, re.I), [])
            self.assertEqual(re.findall(r"\bon[a-z]+\s*=", content, re.I), [])

        # Verify ?v=N asset parity across index.html, theme-boot.js, theme-engine.js, app.js
        theme_engine_js = (PUBLIC_DIR / "theme-engine.js").read_text(encoding="utf-8")
        m_ver = re.search(r'ASSET_VERSION\s*=\s*"(\d+)"', theme_engine_js)
        self.assertIsNotNone(m_ver)
        ver = m_ver.group(1)
        self.assertEqual(ver, "42")
        self.assertIn(f'/theme-boot.js?v={ver}', html)
        self.assertIn(f'/styles.css?v={ver}', html)
        self.assertIn(f'/tree.css?v={ver}', html)
        self.assertIn(f'/app.js?v={ver}', html)
        self.assertIn(f'/favicon.svg?v={ver}', html)
        self.assertIn(f'/manifest.webmanifest?v={ver}', html)

        # Verify browser favicon + PWA manifest & raster PNG icons serve with valid MIME types
        for asset_path, expected_ct in (
            ("/favicon.svg", "image/svg+xml"),
            ("/favicon.ico", "image/x-icon"),
            ("/manifest.webmanifest", "application/manifest+json"),
            ("/icons/icon-192.png", "image/png"),
            ("/icons/icon-512.png", "image/png"),
            ("/icons/apple-touch-icon.png", "image/png"),
        ):
            st_ic, hdrs_ic, raw_ic = client.request("GET", f"{asset_path}?v={ver}", raw_bytes=True)
            self.assertEqual(st_ic, 200, f"Expected 200 for {asset_path}")
            self.assertIn(expected_ct, hdrs_ic.get("content-type", ""))
            self.assertGreater(len(raw_ic), 100)
        self.assertIn(f'?v={ver}', (PUBLIC_DIR / "theme-boot.js").read_text(encoding="utf-8"))
        app_js = (PUBLIC_DIR / "app.js").read_text(encoding="utf-8")
        self.assertIn(f'./theme-engine.js?v={ver}', app_js)
        self.assertIn(f'./tree.js?v={ver}', app_js)
        modals_js = (PUBLIC_DIR / "js" / "modals.js").read_text(encoding="utf-8")
        self.assertIn(f'../print.js?v={ver}', modals_js)

        # Verify GET /api/themes returns the unified Modern Field Atlas theme + Cache-Control: no-store
        status, hdrs, themes_data = client.request("GET", "/api/themes")
        self.assertEqual(status, 200)
        self.assertEqual(hdrs.get("cache-control"), "no-store")
        themes = themes_data["themes"]
        self.assertEqual(len(themes), 1)
        self.assertEqual({t["id"] for t in themes}, {"atlas"})
        for t in themes:
            s_status, _, _ = client.request("GET", f"{t['stylesheetUrl']}?v={ver}")
            self.assertEqual(s_status, 200, f"Missing stylesheet {t['stylesheetUrl']}")

        # Verify GET /api/health returns 200 {"ok": True} with Cache-Control: no-store
        status, hdrs, health = client.request("GET", "/api/health")
        self.assertEqual(status, 200)
        self.assertEqual(hdrs.get("cache-control"), "no-store")
        self.assertEqual(health, {"ok": True})

        # Verify Cache-Control: no-store even on unauthenticated 401 /api/auth/me
        status, hdrs, err = client.request("GET", "/api/auth/me")
        self.assertEqual(status, 401)
        self.assertEqual(hdrs.get("cache-control"), "no-store")
        self.assertIn("error", err)

    def test_full_end_to_end_flows_with_real_catalog(self) -> None:
        admin_client = self._client()
        learner_client = self._client()

        # 1. Bootstrap status -> needs_setup=True
        st, hdrs, bs = admin_client.request("GET", "/api/auth/bootstrap-status")
        self.assertEqual(st, 200)
        self.assertEqual(hdrs.get("cache-control"), "no-store")
        self.assertTrue(bs["needs_setup"])

        # 2. Bootstrap Admin -> 201 + cookie + default_view="admin"
        st, hdrs, boot_res = admin_client.request(
            "POST", "/api/auth/bootstrap", {"name": "Mom", "pin": "1234"}
        )
        self.assertEqual(st, 201)
        self.assertEqual(hdrs.get("cache-control"), "no-store")
        self.assertIn("lc_session", admin_client.cookies)
        self.assertEqual(boot_res["default_view"], "admin")
        admin_id = boot_res["user"]["id"]

        # Preferences update (and graceful legacy themeId normalization -> atlas)
        st, _, pref_res = admin_client.request(
            "PUT",
            "/api/me/preferences",
            {"themeId": "skyrim", "theme": "light", "accentColor": "#2D6CDF"},
        )
        self.assertEqual(st, 200)
        self.assertEqual(pref_res["preferences"]["themeId"], "atlas")
        self.assertEqual(pref_res["preferences"]["theme"], "light")
        self.assertEqual(pref_res["preferences"]["accentColor"], "#2D6CDF")

        # Create learners + second admin
        st, _, u_sam = admin_client.request(
            "POST", "/api/admin/users", {"name": "Sam", "role": "learner", "pin": "2222"}
        )
        self.assertEqual(st, 201)
        sam_id = u_sam["user"]["id"]

        st, _, u_maya = admin_client.request(
            "POST", "/api/admin/users", {"name": "Maya", "role": "learner", "pin": "3333"}
        )
        self.assertEqual(st, 201)
        maya_id = u_maya["user"]["id"]

        # Admin grants Maya L4 on safety-readiness.kitchen-safety directly
        st, _, end_maya = admin_client.request(
            "POST",
            "/api/endorsements",
            {"learner_id": maya_id, "skill_id": "safety-readiness.kitchen-safety", "level": 4.0},
        )
        self.assertEqual(st, 201)
        self.assertEqual(end_maya["skill"]["effective_level"], 4.0)

        # 3. Learner login (0 active skills) -> default_view="tree"
        st, _, login_res = learner_client.request(
            "POST", "/api/auth/login", {"user_id": sam_id, "pin": "2222"}
        )
        self.assertEqual(st, 200)
        self.assertEqual(login_res["default_view"], "tree")
        self.assertEqual(login_res["active_skill_count"], 0)

        # 4. GET /api/state -> active core domains (>=15, resilient to 5·7·5 17-domain split)
        st, hdrs, state = learner_client.request("GET", "/api/state")
        self.assertEqual(st, 200)
        self.assertEqual(hdrs.get("cache-control"), "no-store")
        self.assertGreaterEqual(len(state["domains"]), 15)
        self.assertGreaterEqual(len(state["skills"]), 140)
        active_domain_count = len(state["domains"])
        active_skill_count = len(state["skills"])

        # 5. Toggle active skill -> default_view becomes "home"
        st, _, tog = learner_client.request(
            "POST", "/api/active-skills/toggle", {"skill_id": "safety-readiness.kitchen-safety"}
        )
        self.assertEqual(st, 200)
        self.assertTrue(tog["is_active"])
        self.assertEqual(tog["active_skill_ids"], ["safety-readiness.kitchen-safety"])

        st, _, me_sam = learner_client.request("GET", "/api/auth/me")
        self.assertEqual(st, 200)
        self.assertEqual(me_sam["default_view"], "home")
        self.assertEqual(me_sam["active_skill_count"], 1)

        # 6. Inline PIN sign-off WITHOUT switching Sam's session:
        #    (a) Maya (L4 peer) endorses Sam at 3.0 -> pending 1/2
        st, _, inline_peer = learner_client.request(
            "POST",
            "/api/endorsements",
            {
                "learner_id": sam_id,
                "skill_id": "safety-readiness.kitchen-safety",
                "level": 3.0,
                "approver_id": maya_id,
                "approver_pin": "3333",
            },
        )
        self.assertEqual(st, 201)
        self.assertEqual(inline_peer["skill"]["effective_level"], 0.0)
        self.assertEqual(inline_peer["skill"]["pending_peer_endorsement"]["count"], 1)

        #    (b) Maya (L4 peer) trying 3.5 -> 403 Forbidden
        st, _, err_35 = learner_client.request(
            "POST",
            "/api/endorsements",
            {
                "learner_id": sam_id,
                "skill_id": "safety-readiness.kitchen-safety",
                "level": 3.5,
                "approver_id": maya_id,
                "approver_pin": "3333",
            },
        )
        self.assertEqual(st, 403)

        #    (c) Admin (Mom) signs off inline with PIN 1234 at 3.0 -> unlocks cooking-nutrition!
        st, _, inline_admin = learner_client.request(
            "POST",
            "/api/endorsements",
            {
                "learner_id": sam_id,
                "skill_id": "safety-readiness.kitchen-safety",
                "level": 3.0,
                "approver_id": admin_id,
                "approver_pin": "1234",
            },
        )
        self.assertEqual(st, 201)
        self.assertEqual(inline_admin["skill"]["effective_level"], 3.0)
        self.assertNotIn("rpg", inline_admin)
        self.assertEqual(
            inline_admin["progress_summary"]["by_tree"]["life-curriculum"]["proficient_count"],
            1,
        )

        # Verify session is STILL Sam!
        st, _, still_sam = learner_client.request("GET", "/api/auth/me")
        self.assertEqual(st, 200)
        self.assertEqual(still_sam["user"]["id"], sam_id)

        # Verify cooking-nutrition unlocked in Sam's state + de-gamified payload shape
        st, _, sam_state2 = learner_client.request("GET", "/api/state")
        for absent_key in ("rpg", "rank_ladder", "xp_history"):
            self.assertNotIn(absent_key, sam_state2)
        for sk in sam_state2["skills"]:
            self.assertNotIn("xp_earned", sk)
        self.assertIn("by_tree", sam_state2["progress_summary"])
        cooking_dom = next(d for d in sam_state2["domains"] if d["id"] == "cooking-nutrition")
        self.assertTrue(cooking_dom["unlocked"])

        # 7. Placement quiz submit (strict <= 2.0 clamp) + Admin batch review
        st, _, quiz = learner_client.request("GET", "/api/domains/cooking-nutrition/quiz")
        self.assertEqual(st, 200)
        self.assertEqual(quiz["schema_version"], 2)
        self.assertEqual(quiz["max_level"], 2.0)
        self.assertTrue(len(quiz["skill_checks"]) > 0)
        first_q_sid = quiz["skill_checks"][0]["skill_id"]

        st, _, qsub = learner_client.request(
            "POST",
            "/api/domains/cooking-nutrition/quiz/submit",
            {"proposals": [{"skill_id": first_q_sid, "proposed_level": 4.0, "score": "3/3"}]},
        )
        self.assertEqual(st, 201)
        self.assertFalse(qsub["confirmed"])
        # Server MUST hard-clamp proposed_level <= 2.0!
        self.assertEqual(qsub["submission"]["proposals"][0]["proposed_level"], 2.0)
        self.assertEqual(qsub["submission"]["proposals"][0]["score"], "3/3")
        sub_id = qsub["submission"]["id"]

        st, _, placements = admin_client.request("GET", "/api/admin/placements")
        self.assertEqual(st, 200)
        self.assertEqual(len(placements["placements"]), 1)

        # Verify GET /api/admin/users returns operational stats only (no XP/level/rank/l4_count)
        st, _, admin_users_res = admin_client.request("GET", "/api/admin/users")
        self.assertEqual(st, 200)
        sam_admin_row = next(u for u in admin_users_res["users"] if u["id"] == sam_id)
        for retired in ("total_xp", "level", "rank_title", "l4_count"):
            self.assertNotIn(retired, sam_admin_row)
        self.assertEqual(sam_admin_row["pending_placements_count"], 1)
        self.assertEqual(sam_admin_row["active_skill_count"], 1)

        st, _, rev = admin_client.request(
            "POST",
            f"/api/admin/placements/{sub_id}/review",
            {"decisions": [{"skill_id": first_q_sid, "approved_level": 2.5}]},
        )
        self.assertEqual(st, 200)
        self.assertEqual(rev["endorsements_created"], 1)

        st, _, placements_after = admin_client.request("GET", "/api/admin/placements")
        self.assertEqual(len(placements_after["placements"]), 0)

        # 8. Rollback preview + commit + undo (revoke Mom on kitchen-safety -> suspends first_q_sid!)
        st, _, prev = admin_client.request(
            "POST",
            "/api/admin/rollbacks/preview",
            {
                "mode": "single",
                "target_approver_a": admin_id,
                "skill_id": "safety-readiness.kitchen-safety",
            },
        )
        self.assertEqual(st, 200)
        self.assertEqual(prev["affected_endorsement_count"], 2)  # Maya L4 + Sam L3.0
        self.assertGreaterEqual(prev["total_newly_suspended"], 1)

        st, _, rb = admin_client.request(
            "POST",
            "/api/admin/rollbacks",
            {
                "mode": "single",
                "target_approver_a": admin_id,
                "skill_id": "safety-readiness.kitchen-safety",
                "reason": "Verification rollback",
            },
        )
        self.assertEqual(st, 201)
        batch_id = rb["batch"]["id"]

        st, _, sam_suspended = learner_client.request("GET", "/api/state")
        q_skill_after = next(s for s in sam_suspended["skills"] if s["id"] == first_q_sid)
        self.assertEqual(q_skill_after["status"], "locked_suspended")
        self.assertEqual(q_skill_after["effective_level"], 0.0)

        st, _, undo_res = admin_client.request("POST", f"/api/admin/rollbacks/{batch_id}/undo")
        self.assertEqual(st, 200)
        self.assertEqual(undo_res["restored_count"], 2)

        st, _, sam_restored = learner_client.request("GET", "/api/state")
        q_skill_rest = next(s for s in sam_restored["skills"] if s["id"] == first_q_sid)
        self.assertEqual(q_skill_rest["status"], "unlocked")
        self.assertEqual(q_skill_rest["effective_level"], 2.5)

        # 9. Curriculum override (save + clear with override_data: null AND {})
        st, _, cur = admin_client.request("GET", "/api/admin/curriculum")
        self.assertEqual(st, 200)
        self.assertGreater(len(cur["domains"]), active_domain_count)
        self.assertGreater(len(cur["skills"]), active_skill_count)
        self.assertEqual(
            len(cur["domains"]),
            sum(p["domain_count"] for p in cur["packs"].values()),
        )
        self.assertEqual(
            len(cur["skills"]),
            sum(p["skill_count"] for p in cur["packs"].values()),
        )

        st, _, ov = admin_client.request(
            "PUT",
            "/api/admin/curriculum/override",
            {
                "entity_type": "skill",
                "entity_id": "safety-readiness.kitchen-safety",
                "pack_id": "life-ring-1",
                "override_data": {"name": "Camp Kitchen Safety"},
            },
        )
        self.assertEqual(st, 200)
        self.assertEqual(ov["override"]["override_data"]["name"], "Camp Kitchen Safety")

        st, _, sam_ov = learner_client.request("GET", "/api/state")
        ks = next(s for s in sam_ov["skills"] if s["id"] == "safety-readiness.kitchen-safety")
        self.assertEqual(ks["name"], "Camp Kitchen Safety")
        self.assertTrue(ks["is_overridden"])

        # Clear override with explicit override_data: null (contract: Reset to Pack Default)
        st, _, ov_clr = admin_client.request(
            "PUT",
            "/api/admin/curriculum/override",
            {
                "entity_type": "skill",
                "entity_id": "safety-readiness.kitchen-safety",
                "pack_id": "life-ring-1",
                "disabled": False,
                "override_data": None,
            },
        )
        self.assertEqual(st, 200)
        st, _, sam_clr = learner_client.request("GET", "/api/state")
        ks_clr = next(s for s in sam_clr["skills"] if s["id"] == "safety-readiness.kitchen-safety")
        self.assertFalse(ks_clr["is_overridden"])

        # 10. Sync source CRUD
        st, _, src_save = admin_client.request(
            "POST",
            "/api/admin/sync/sources",
            {
                "pack_id": "life-ring-1",
                "repo_url": "https://github.com/example/lifecurriculum",
                "branch": "main",
                "subpath": "packs/life-ring-1",
            },
        )
        self.assertEqual(st, 200)
        self.assertEqual(src_save["source"]["pack_id"], "life-ring-1")

        st, _, src_list = admin_client.request("GET", "/api/admin/sync/sources")
        self.assertEqual(st, 200)
        self.assertEqual(len(src_list["sources"]), 1)

        # Logout clears cookie
        st, _, _ = learner_client.request("POST", "/api/auth/logout")
        self.assertEqual(st, 200)
        st, _, _ = learner_client.request("GET", "/api/auth/me")
        self.assertEqual(st, 401)

    def test_inline_guide_pin_quiz_confirmation_and_phase3_api_contracts(self) -> None:
        admin_client = self._client()
        learner_client = self._client()

        st, _, boot = admin_client.request(
            "POST", "/api/auth/bootstrap", {"name": "GuideMom", "pin": "1234"}
        )
        self.assertEqual(st, 201)
        admin_id = boot["user"]["id"]

        st, _, u_sam = admin_client.request(
            "POST", "/api/admin/users", {"name": "Sam", "role": "learner", "pin": "2222"}
        )
        self.assertEqual(st, 201)
        sam_id = u_sam["user"]["id"]

        st, _, u_peer = admin_client.request(
            "POST", "/api/admin/users", {"name": "PeerKid", "role": "learner", "pin": "3333"}
        )
        self.assertEqual(st, 201)
        peer_id = u_peer["user"]["id"]

        st, _, _ = learner_client.request("POST", "/api/auth/login", {"user_id": sam_id, "pin": "2222"})
        self.assertEqual(st, 200)

        # Verify GET /api/state exposes Phase 3 fields
        st, _, state = learner_client.request("GET", "/api/state")
        self.assertEqual(st, 200)
        self.assertIn("ring_breadth", state)
        self.assertIn("1", state["ring_breadth"])
        self.assertEqual(state["ring_breadth"]["1"]["core_domains_total"], 5)
        self.assertFalse(state["ring_breadth"]["1"]["roots_ready_2"])
        safety_dom = next(d for d in state["domains"] if d["id"] == "safety-readiness")
        self.assertEqual(safety_dom["quiz_schema_version"], 2)
        ks_skill = next(s for s in state["skills"] if s["id"] == "safety-readiness.kitchen-safety")
        self.assertEqual(ks_skill["skill_type"], "capability")
        self.assertIsInstance(ks_skill["resources"], list)
        self.assertGreaterEqual(len(ks_skill["resources"]), 1)
        self.assertTrue(ks_skill["has_quiz_check"])

        # Wrong Guide PIN -> 401
        st, _, _ = learner_client.request(
            "POST",
            "/api/domains/safety-readiness/quiz/submit",
            {
                "proposals": [{"skill_id": "safety-readiness.kitchen-safety", "proposed_level": 2.0}],
                "approver_id": admin_id,
                "approver_pin": "9999",
            },
        )
        self.assertEqual(st, 401)

        # Non-admin approver PIN -> 403
        st, _, _ = learner_client.request(
            "POST",
            "/api/domains/safety-readiness/quiz/submit",
            {
                "proposals": [{"skill_id": "safety-readiness.kitchen-safety", "proposed_level": 2.0}],
                "approver_id": peer_id,
                "approver_pin": "3333",
            },
        )
        self.assertEqual(st, 403)

        # Learner trying confirm_immediately without PIN -> 403
        st, _, _ = learner_client.request(
            "POST",
            "/api/domains/safety-readiness/quiz/submit",
            {
                "proposals": [{"skill_id": "safety-readiness.kitchen-safety", "proposed_level": 2.0}],
                "confirm_immediately": True,
            },
        )
        self.assertEqual(st, 403)

        # Valid inline Guide PIN -> immediate confirmation, strict <= 2.0 clamp, instant XP, session stays Sam!
        st, _, conf = learner_client.request(
            "POST",
            "/api/domains/safety-readiness/quiz/submit",
            {
                "proposals": [
                    {
                        "skill_id": "safety-readiness.situational-awareness",
                        "proposed_level": 3.5,
                        "score": "3/3",
                        "safety_review_required": False,
                    },
                    {
                        "skill_id": "safety-readiness.kitchen-safety",
                        "proposed_level": 1.0,
                        "score": "2/3",
                        "safety_review_required": True,
                    },
                ],
                "approver_id": admin_id,
                "approver_pin": "1234",
            },
        )
        self.assertEqual(st, 201)
        self.assertTrue(conf["confirmed"])
        self.assertEqual(conf["endorsed_count"], 2)
        self.assertEqual(conf["submission"]["status"], "reviewed")
        self.assertEqual(conf["submission"]["reviewed_by_admin_id"], admin_id)
        self.assertEqual(conf["submission"]["proposals"][0]["proposed_level"], 2.0)
        self.assertEqual(conf["submission"]["proposals"][1]["safety_review_required"], True)
        self.assertNotIn("rpg", conf)
        self.assertEqual(
            conf["progress_summary"]["by_tree"]["life-curriculum"]["foundations_count"],
            1,
        )

        # Session is still Sam
        st, _, me = learner_client.request("GET", "/api/auth/me")
        self.assertEqual(st, 200)
        self.assertEqual(me["user"]["id"], sam_id)

        # Admin session confirm_immediately=True works in 1 click without PIN
        st, _, admin_conf = admin_client.request(
            "POST",
            "/api/domains/safety-readiness/quiz/submit",
            {
                "learner_id": sam_id,
                "proposals": [{"skill_id": "safety-readiness.emergency-call-readiness", "proposed_level": 2.0}],
                "confirm_immediately": True,
            },
        )
        self.assertEqual(st, 201)
        self.assertTrue(admin_conf["confirmed"])
        self.assertEqual(admin_conf["endorsed_count"], 1)
        self.assertNotIn("rpg", admin_conf)
        self.assertEqual(
            admin_conf["progress_summary"]["by_tree"]["life-curriculum"]["foundations_count"],
            2,
        )

        # Override with unsafe URL rejected (400), valid resource accepted (200)
        st, _, _ = admin_client.request(
            "PUT",
            "/api/admin/curriculum/override",
            {
                "entity_type": "skill",
                "entity_id": "safety-readiness.kitchen-safety",
                "pack_id": "life-ring-1",
                "override_data": {
                    "resources": [
                        {
                            "title": "Bad Link",
                            "type": "guide",
                            "author_or_source": "Evil",
                            "url": "javascript:alert(1)",
                            "age_band": "all-ages",
                            "covers_levels": ["2.0"],
                            "duration_or_scope": "1 min",
                            "notes": "Should be rejected.",
                        }
                    ]
                },
            },
        )
        self.assertEqual(st, 400)

        st, _, _ = admin_client.request(
            "PUT",
            "/api/admin/curriculum/override",
            {
                "entity_type": "skill",
                "entity_id": "safety-readiness.kitchen-safety",
                "pack_id": "life-ring-1",
                "override_data": {
                    "resources": [
                        {
                            "title": "NFPA Kitchen Fire Safety",
                            "type": "guide",
                            "author_or_source": "NFPA",
                            "url": "https://www.nfpa.org/",
                            "age_band": "all-ages",
                            "covers_levels": ["2.0"],
                            "duration_or_scope": "5 min",
                            "notes": "Trusted kitchen safety rules.",
                        }
                    ]
                },
            },
        )
        self.assertEqual(st, 200)

        st, _, state_after = learner_client.request("GET", "/api/state")
        ks_after = next(s for s in state_after["skills"] if s["id"] == "safety-readiness.kitchen-safety")
        self.assertEqual(len(ks_after["resources"]), 1)
        self.assertEqual(ks_after["resources"][0]["title"], "NFPA Kitchen Fire Safety")

    def test_custom_skill_endpoint_isolated_packs_dir(self) -> None:
        # Run a separate server pointing at a temp copy of packs/ to test custom-skill POST safely
        temp_packs = Path(self.tmpdir.name) / "packs_copy"
        shutil.copytree(REAL_PACKS_DIR, temp_packs)
        db2 = db.init_db(db.get_connection(Path(self.tmpdir.name) / "custom.db"))
        srv2 = server.LifeCurriculumServer(
            ("127.0.0.1", 0),
            server.LifeCurriculumHandler,
            conn=db2,
            public_dir=PUBLIC_DIR,
            packs_dir=temp_packs,
        )
        t2 = threading.Thread(target=srv2.serve_forever, daemon=True)
        t2.start()
        try:
            c = _HttpSession("127.0.0.1", srv2.server_address[1])
            c.request("POST", "/api/auth/bootstrap", {"name": "Admin", "pin": "1234"})
            st, _, res = c.request(
                "POST",
                "/api/admin/curriculum/custom-skill",
                {
                    "domain_id": "cooking-nutrition",
                    "name": "Dutch Oven Baking",
                    "summary": "Bake bread and stew in a cast iron Dutch oven.",
                    "skill_type": "capability",
                    "resources": [
                        {
                            "title": "Scouting Fieldbook",
                            "type": "book",
                            "author_or_source": "Scouting America",
                            "age_band": "all-ages",
                            "covers_levels": ["2.0", "3.0"],
                            "duration_or_scope": "Camp Cooking chapter",
                            "notes": "Classic coal spacing chart for Dutch ovens.",
                        }
                    ],
                    "unlock_rules": None,
                    "scale": {
                        "2.0": {"label": "Foundational", "criteria": ["Knows coal spacing."]},
                        "3.0": {"label": "Target", "criteria": ["Bakes bread evenly."]},
                        "4.0": {"label": "Advanced", "criteria": ["Leads camp bake."]},
                    },
                },
            )
            self.assertEqual(st, 201)
            self.assertEqual(res["skill"]["id"], "cooking-nutrition.dutch-oven-baking")
            self.assertEqual(res["skill"]["skill_type"], "capability")
            self.assertEqual(len(res["skill"]["resources"]), 1)
            self.assertTrue(
                (temp_packs / "local-custom" / "domains" / "cooking-nutrition" / "skills" / "dutch-oven-baking.json").is_file()
            )
            # Unsafe javascript: resource rejected with 400
            st_bad, _, _ = c.request(
                "POST",
                "/api/admin/curriculum/custom-skill",
                {
                    "domain_id": "cooking-nutrition",
                    "name": "Bad Resource Skill",
                    "summary": "Has bad resource.",
                    "resources": [
                        {
                            "title": "Bad",
                            "type": "video",
                            "author_or_source": "Evil",
                            "url": "javascript:alert(1)",
                            "age_band": "all-ages",
                            "covers_levels": ["2.0"],
                            "duration_or_scope": "1 min",
                            "notes": "Should fail.",
                        }
                    ],
                    "unlock_rules": None,
                    "scale": {
                        "2.0": {"label": "Foundational", "criteria": ["C1"]},
                        "3.0": {"label": "Target", "criteria": ["C2"]},
                        "4.0": {"label": "Advanced", "criteria": ["C3"]},
                    },
                },
            )
            self.assertEqual(st_bad, 400)
        finally:
            srv2.shutdown()
            srv2.server_close()
            db2.close()

    def test_security_csrf_content_type_and_pin_rate_limit_http(self) -> None:
        client = self._client()
        st, _, boot = client.request("POST", "/api/auth/bootstrap", {"name": "Guide", "pin": "1234"})
        self.assertEqual(st, 201)
        admin_id = boot["user"]["id"]

        # 1. Cross-origin Origin header rejected with 403
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        conn.request(
            "POST",
            "/api/auth/logout",
            body=b"{}",
            headers={"Content-Type": "application/json", "Origin": "https://evil.example"},
        )
        resp = conn.getresponse()
        resp.read()
        conn.close()
        self.assertEqual(resp.status, 403)

        # 2. Non-JSON Content-Type on non-empty POST body rejected with 415
        conn2 = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        conn2.request(
            "POST",
            "/api/auth/login",
            body=b'{"user_id": 1, "pin": "1234"}',
            headers={"Content-Type": "text/plain"},
        )
        resp2 = conn2.getresponse()
        resp2.read()
        conn2.close()
        self.assertEqual(resp2.status, 415)

        # 3. 5 wrong PINs return 429 + Retry-After header
        for _ in range(4):
            s, _, _ = client.request("POST", "/api/auth/login", {"user_id": admin_id, "pin": "9999"})
            self.assertEqual(s, 401)
        s5, hdrs5, body5 = client.request("POST", "/api/auth/login", {"user_id": admin_id, "pin": "9999"})
        self.assertEqual(s5, 429)
        self.assertIn("retry-after", hdrs5)
        self.assertEqual(int(hdrs5["retry-after"]), 60)
        self.assertIn("wait", body5["error"].lower())


        # 4. Non-dict resolutions on /api/admin/sync/apply rejected cleanly with 400
        st_bad_res, _, _ = client.request(
            "POST",
            "/api/admin/sync/apply",
            {"sync_token": "fake-token", "resolutions": ["not-a-dict"]},
        )
        self.assertEqual(st_bad_res, 400)

    def test_admin_backup_download_endpoint(self) -> None:
        anon_client = self._client()
        admin_client = self._client()
        learner_client = self._client()

        # Unauthenticated -> 401
        st_unauth, _, _ = anon_client.request("GET", "/api/admin/backup")
        self.assertEqual(st_unauth, 401)

        # Bootstrap Admin + create Learner
        st, _, _ = admin_client.request("POST", "/api/auth/bootstrap", {"name": "Mom", "pin": "1234"})
        self.assertEqual(st, 201)
        st, _, u_sam = admin_client.request(
            "POST", "/api/admin/users", {"name": "Sam", "role": "learner", "pin": "2222"}
        )
        self.assertEqual(st, 201)
        sam_id = u_sam["user"]["id"]

        # Learner -> 403 Forbidden
        st, _, _ = learner_client.request(
            "POST", "/api/auth/login", {"user_id": sam_id, "pin": "2222"}
        )
        self.assertEqual(st, 200)
        st_forbidden, _, _ = learner_client.request("GET", "/api/admin/backup")
        self.assertEqual(st_forbidden, 403)

        # Admin -> 200 valid zip containing readable SQLite DB with users intact
        st_ok, hdrs, raw_zip = admin_client.request("GET", "/api/admin/backup", raw_bytes=True)
        self.assertEqual(st_ok, 200)
        self.assertEqual(hdrs.get("content-type"), "application/zip")
        self.assertEqual(hdrs.get("cache-control"), "no-store")
        disp = hdrs.get("content-disposition", "")
        self.assertRegex(disp, r'^attachment; filename="workcurriculum-backup-\d{8}-\d{6}\.zip"$')

        with zipfile.ZipFile(io.BytesIO(raw_zip), "r") as zf:
            names = zf.namelist()
            self.assertIn("workcurriculum.db", names)
            extracted_db = Path(self.tmpdir.name) / "restored_check.db"
            extracted_db.write_bytes(zf.read("workcurriculum.db"))

        check_conn = sqlite3.connect(str(extracted_db))
        try:
            user_names = {
                row[0] for row in check_conn.execute("SELECT name FROM users").fetchall()
            }
            self.assertEqual(user_names, {"Mom", "Sam"})
        finally:
            check_conn.close()

        # Verify packs/local-custom/ files are also bundled when present
        temp_packs = Path(self.tmpdir.name) / "backup_packs"
        custom_file = temp_packs / "local-custom" / "pack.json"
        custom_file.parent.mkdir(parents=True, exist_ok=True)
        custom_file.write_text('{"id": "local-custom", "name": "Local Custom"}\n', encoding="utf-8")
        orig_packs_dir = self.httpd.packs_dir
        self.httpd.packs_dir = temp_packs
        try:
            st_custom, _, raw_zip2 = admin_client.request("GET", "/api/admin/backup", raw_bytes=True)
            self.assertEqual(st_custom, 200)
            with zipfile.ZipFile(io.BytesIO(raw_zip2), "r") as zf2:
                self.assertIn("workcurriculum.db", zf2.namelist())
                self.assertIn("packs/local-custom/pack.json", zf2.namelist())
        finally:
            self.httpd.packs_dir = orig_packs_dir

    def test_user_tree_preferences_api_endpoint_and_permissions(self) -> None:
        temp_packs = Path(self.tmpdir.name) / "two_tree_api_packs"
        for pack_id, tree_id, tree_name, tree_desc, dom_id, skill_slug in (
            (
                "life-ring-1",
                "life-curriculum",
                "Life Curriculum",
                "Everyday life skills.",
                "roots",
                "knots",
            ),
            (
                "cyber-core",
                "cyber-curriculum",
                "CyberCurriculum",
                "Defensive security track.",
                "net",
                "packets",
            ),
        ):
            sdir = temp_packs / pack_id / "domains" / dom_id / "skills"
            sdir.mkdir(parents=True, exist_ok=True)
            (temp_packs / pack_id / "pack.json").write_text(
                json.dumps(
                    {
                        "id": pack_id,
                        "name": tree_name,
                        "version": "1.0.0",
                        "description": tree_desc,
                        "tree_id": tree_id,
                        "tree_name": tree_name,
                        "tree_description": tree_desc,
                    }
                ),
                encoding="utf-8",
            )
            (temp_packs / pack_id / "domains" / dom_id / "domain.json").write_text(
                json.dumps(
                    {
                        "id": dom_id,
                        "name": dom_id.title(),
                        "short_name": dom_id.title(),
                        "ring": 1,
                        "order": 1,
                        "description": dom_id,
                        "unlock_rules": None,
                    }
                ),
                encoding="utf-8",
            )
            (sdir / f"{skill_slug}.json").write_text(
                json.dumps(
                    {
                        "id": f"{dom_id}.{skill_slug}",
                        "domain_id": dom_id,
                        "name": skill_slug.title(),
                        "summary": "Skill",
                        "order": 1,
                        "unlock_rules": None,
                        "scale": {
                            "2.0": {"label": "F", "criteria": ["c"]},
                            "3.0": {"label": "M", "criteria": ["c"]},
                            "4.0": {"label": "A", "criteria": ["c"]},
                        },
                    }
                ),
                encoding="utf-8",
            )

        orig_packs_dir = self.httpd.packs_dir
        self.httpd.packs_dir = temp_packs
        try:
            admin_client = self._client()
            learner_client = self._client()
            st, _, _ = admin_client.request("POST", "/api/auth/bootstrap", {"name": "Guide", "pin": "1234"})
            self.assertEqual(st, 201)
            st, _, u_sam = admin_client.request(
                "POST", "/api/admin/users", {"name": "Sam", "role": "learner", "pin": "2222"}
            )
            self.assertEqual(st, 201)
            sam_id = u_sam["user"]["id"]
            st, _, _ = learner_client.request("POST", "/api/auth/login", {"user_id": sam_id, "pin": "2222"})
            self.assertEqual(st, 200)

            # Default state: only life-curriculum visible; cyber-curriculum behind '+ Tree'
            st, _, state0 = learner_client.request("GET", "/api/state")
            self.assertEqual(st, 200)
            self.assertEqual(state0["visible_tree_ids"], ["life-curriculum"])
            self.assertEqual(len(state0["trees"]), 2)
            self.assertEqual(
                state0["ring_breadth_by_tree"]["life-curriculum"]["1"]["core_domains_total"], 1
            )
            self.assertEqual(
                state0["ring_breadth_by_tree"]["cyber-curriculum"]["1"]["core_domains_total"], 1
            )

            # Cannot hide final visible tree -> 400
            st_err, _, _ = learner_client.request(
                "PUT", "/api/me/trees", {"tree_id": "life-curriculum", "visible": False}
            )
            self.assertEqual(st_err, 400)

            # Learner adds cyber-curriculum -> 200
            st_add, hdrs_add, res_add = learner_client.request(
                "PUT", "/api/me/trees", {"tree_id": "cyber-curriculum", "visible": True}
            )
            self.assertEqual(st_add, 200)
            self.assertEqual(hdrs_add.get("cache-control"), "no-store")
            self.assertEqual(res_add["visible_tree_ids"], ["life-curriculum", "cyber-curriculum"])

            # Non-admin trying to modify Guide's trees -> 403
            st_forb, _, _ = learner_client.request(
                "PUT",
                "/api/me/trees",
                {"tree_id": "cyber-curriculum", "visible": True, "learner_id": 1},
            )
            self.assertEqual(st_forb, 403)

            # Admin inspecting Sam can remove cyber-curriculum -> 200
            st_adm, _, res_adm = admin_client.request(
                "PUT",
                "/api/me/trees",
                {"tree_id": "cyber-curriculum", "visible": False, "learner_id": sam_id},
            )
            self.assertEqual(st_adm, 200)
            self.assertEqual(res_adm["visible_tree_ids"], ["life-curriculum"])
        finally:
            self.httpd.packs_dir = orig_packs_dir


if __name__ == "__main__":
    unittest.main()
