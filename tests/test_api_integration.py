"""End-to-end HTTP integration tests against real ThreadingHTTPServer and real packs/ catalog."""

from __future__ import annotations

import http.client
import io
import json
import os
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
from unittest import mock

import server
from lc_engine import auth, crypto, db, migrations
from lc_engine.identity import local, throttle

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
        headers: Optional[Dict[str, str]] = None,
    ) -> Tuple[int, Dict[str, str], Any]:
        conn = http.client.HTTPConnection(self.host, self.port, timeout=10)
        req_headers: Dict[str, str] = dict(headers or {})
        if self.cookies:
            req_headers["Cookie"] = "; ".join(f"{k}={v}" for k, v in self.cookies.items())
        body_bytes: Optional[bytes] = None
        if json_body is not None:
            req_headers["Content-Type"] = "application/json"
            body_bytes = json.dumps(json_body).encode("utf-8")

        conn.request(method, path, body=body_bytes, headers=req_headers)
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
        self._env_patch = mock.patch.dict(
            os.environ,
            {"WC_PBKDF2_ITERATIONS": "10000", "WC_SETUP_TOKEN": "test-setup-token-123"},
        )
        self._env_patch.start()
        self.tmpdir = tempfile.TemporaryDirectory()
        self.db_path = Path(self.tmpdir.name) / "api_test.db"
        self.conn = db.init_db(db.get_connection(self.db_path))
        throttle.reset_auth_throttle(self.conn)
        self.httpd = server.WorkCurriculumServer(
            ("127.0.0.1", 0),
            server.WorkCurriculumHandler,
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
        self._env_patch.stop()

    def _client(self) -> _HttpSession:
        return _HttpSession("127.0.0.1", self.port)

    def _bootstrap(self, client: _HttpSession) -> dict:
        st, _, res = client.request(
            "POST",
            "/api/auth/bootstrap",
            {
                "setup_token": "test-setup-token-123",
                "display_name": "Org Admin",
                "username": "orgadmin",
                "password": "org admin passphrase",
            },
        )
        self.assertEqual(st, 201)
        return res

    def test_csp_cache_control_asset_versions_and_themes(self) -> None:
        client = self._client()

        status, hdrs, html = client.request("GET", "/")
        self.assertEqual(status, 200)
        csp = hdrs.get("content-security-policy", "")
        self.assertIn("script-src 'self'", csp)
        self.assertIn("default-src 'self'", csp)
        self.assertIn("object-src 'none'", csp)
        self.assertEqual(hdrs.get("cache-control"), "no-store")
        self.assertEqual(hdrs.get("x-content-type-options"), "nosniff")

        for rel in ("index.html", "print.js"):
            content = (PUBLIC_DIR / rel).read_text(encoding="utf-8")
            self.assertEqual(re.findall(r"<script(?![^>]*\bsrc=)[^>]*>", content, re.I), [])
            self.assertEqual(re.findall(r"\bon[a-z]+\s*=", content, re.I), [])

        theme_engine_js = (PUBLIC_DIR / "theme-engine.js").read_text(encoding="utf-8")
        m_ver = re.search(r'ASSET_VERSION\s*=\s*"(\d+)"', theme_engine_js)
        self.assertIsNotNone(m_ver)
        ver = m_ver.group(1)
        self.assertEqual(ver, "46")
        self.assertIn(f'/theme-boot.js?v={ver}', html)
        self.assertIn(f'/styles.css?v={ver}', html)
        self.assertIn(f'/tree.css?v={ver}', html)
        self.assertIn(f'/app.js?v={ver}', html)
        self.assertIn(f'/favicon.svg?v={ver}', html)
        self.assertIn(f'/manifest.webmanifest?v={ver}', html)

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

        status, hdrs, themes_data = client.request("GET", "/api/themes")
        self.assertEqual(status, 200)
        self.assertEqual(hdrs.get("cache-control"), "no-store")
        themes = themes_data["themes"]
        self.assertEqual(len(themes), 1)
        self.assertEqual({t["id"] for t in themes}, {"atlas"})
        for t in themes:
            s_status, _, _ = client.request("GET", f"{t['stylesheetUrl']}?v={ver}")
            self.assertEqual(s_status, 200, f"Missing stylesheet {t['stylesheetUrl']}")

        status, hdrs, health = client.request("GET", "/api/health")
        self.assertEqual(status, 200)
        self.assertEqual(hdrs.get("cache-control"), "no-store")
        self.assertEqual(health, {"ok": True})

        status, hdrs, err = client.request("GET", "/api/auth/me")
        self.assertEqual(status, 401)
        self.assertEqual(hdrs.get("cache-control"), "no-store")
        self.assertIn("error", err)

    def test_full_end_to_end_m2_flows_with_real_catalog(self) -> None:
        admin_client = self._client()
        mgr_client = self._client()
        sam_client = self._client()
        maya_client = self._client()

        # 1. Pre-auth bootstrap-status leaks ZERO profiles or user names
        st, hdrs, bs = admin_client.request("GET", "/api/auth/bootstrap-status")
        self.assertEqual(st, 200)
        self.assertEqual(hdrs.get("cache-control"), "no-store")
        self.assertEqual(
            set(bs.keys()), {"needs_setup", "oidc_enabled", "oidc_providers", "local_auth_mode"}
        )
        self.assertEqual(bs["oidc_providers"], [])
        self.assertTrue(bs["needs_setup"])

        # Bad setup token rejected (401)
        st_bad_tok, _, _ = admin_client.request(
            "POST",
            "/api/auth/bootstrap",
            {
                "setup_token": "wrong-token",
                "display_name": "Org Admin",
                "username": "orgadmin",
                "password": "org admin passphrase",
            },
        )
        self.assertEqual(st_bad_tok, 401)

        # 2. Bootstrap Super Admin -> 201 + wc_session cookie + default_view="team"
        st, hdrs, boot_res = admin_client.request(
            "POST",
            "/api/auth/bootstrap",
            {
                "setup_token": "test-setup-token-123",
                "display_name": "Org Admin",
                "username": "orgadmin",
                "password": "org admin passphrase",
                "email": "admin@corp.example",
            },
        )
        self.assertEqual(st, 201)
        self.assertEqual(hdrs.get("cache-control"), "no-store")
        self.assertIn("wc_session", admin_client.cookies)
        self.assertEqual(boot_res["default_view"], "team")
        self.assertTrue(boot_res["mfa_setup_recommended"])
        admin_id = boot_res["user"]["id"]

        # Subsequent bootstrap-status still exposes ZERO profiles
        st, _, bs2 = self._client().request("GET", "/api/auth/bootstrap-status")
        self.assertEqual(st, 200)
        self.assertFalse(bs2["needs_setup"])
        self.assertNotIn("profiles", bs2)

        # Preferences update
        st, _, pref_res = admin_client.request(
            "PUT",
            "/api/me/preferences",
            {"themeId": "skyrim", "theme": "light", "accentColor": "#2D6CDF"},
        )
        self.assertEqual(st, 200)
        self.assertEqual(pref_res["preferences"]["themeId"], "atlas")
        self.assertEqual(pref_res["preferences"]["theme"], "light")

        # 3. Create Manager, Sam (reports to Manager), Maya (opted-in L4 peer mentor), and Curriculum Author
        st, _, u_mgr = admin_client.request(
            "POST",
            "/api/admin/users",
            {
                "display_name": "Lee Park",
                "email": "lee@corp.example",
                "job_title": "Eng Manager",
                "username": "lee",
                "password": "lee strong passphrase",
            },
        )
        self.assertEqual(st, 201)
        mgr_id = u_mgr["user"]["id"]

        st, _, u_sam = admin_client.request(
            "POST",
            "/api/admin/users",
            {
                "display_name": "Sam",
                "email": "sam@corp.example",
                "job_title": "Engineer",
                "manager_id": mgr_id,
                "username": "sam",
                "password": "sam strong passphrase",
            },
        )
        self.assertEqual(st, 201)
        sam_id = u_sam["user"]["id"]

        st, _, u_maya = admin_client.request(
            "POST",
            "/api/admin/users",
            {
                "display_name": "Maya",
                "email": "maya@corp.example",
                "mentor_listing_opt_in": True,
                "username": "maya",
                "password": "maya strong passphrase",
            },
        )
        self.assertEqual(st, 201)
        maya_id = u_maya["user"]["id"]

        # Admin grants Maya L4 on safety-readiness.kitchen-safety
        st, _, end_maya = admin_client.request(
            "POST",
            "/api/endorsements",
            {"learner_id": maya_id, "skill_id": "safety-readiness.kitchen-safety", "level": 4.0},
        )
        self.assertEqual(st, 201)
        self.assertEqual(end_maya["skill"]["effective_level"], 4.0)
        self.assertNotIn("progress_summary", end_maya)

        # 4. Login + TOTP enrollment + 2-step MFA login for Sam
        st, _, login_sam = sam_client.request(
            "POST", "/api/auth/login", {"username": "sam", "password": "sam strong passphrase"}
        )
        self.assertEqual(st, 200)
        self.assertEqual(login_sam["default_view"], "tree")

        st, _, totp_setup = sam_client.request("GET", "/api/me/mfa/totp?setup=1")
        self.assertEqual(st, 200)
        step = int(local._TOTP_CLOCK() // 30)
        code = local.compute_totp_code(totp_setup["secret"], step)
        st, _, totp_on = sam_client.request(
            "POST", "/api/me/mfa/totp", {"secret": totp_setup["secret"], "code": code}
        )
        self.assertEqual(st, 200)
        self.assertEqual(len(totp_on["recovery_codes"]), 10)

        # Re-login with TOTP using recovery code (avoids step replay)
        sam_client2 = self._client()
        st, _, mfa_step1 = sam_client2.request(
            "POST", "/api/auth/login", {"username": "sam", "password": "sam strong passphrase"}
        )
        self.assertEqual(st, 200)
        self.assertTrue(mfa_step1["mfa_required"])
        self.assertNotIn("wc_session", sam_client2.cookies)
        st, _, mfa_step2 = sam_client2.request(
            "POST",
            "/api/auth/mfa/verify",
            {"mfa_token": mfa_step1["mfa_token"], "code": totp_on["recovery_codes"][0]},
        )
        self.assertEqual(st, 200)
        self.assertEqual(mfa_step2["user"]["id"], sam_id)
        self.assertIn("wc_session", sam_client2.cookies)
        sam_client = sam_client2

        # 5. State, active skill, and capability-driven approval chips
        st, _, sam_state = sam_client.request("GET", "/api/state")
        self.assertEqual(st, 200)
        self.assertTrue(sam_state["viewer"]["is_self"])
        self.assertIn("progress_summary", sam_state)
        self.assertNotIn("eligible_approvers_by_skill", sam_state)
        self.assertGreaterEqual(len(sam_state["domains"]), 15)
        ks = next(s for s in sam_state["skills"] if s["id"] == "safety-readiness.kitchen-safety")
        chip_ids = {c["id"] for c in ks["approval"]["chips"]}
        self.assertEqual(chip_ids, {mgr_id, maya_id})  # Manager + opted-in L4 Peer (no Super Admin!)

        # Self-endorsement rejected (403)
        st_self, _, _ = sam_client.request(
            "POST",
            "/api/endorsements",
            {"learner_id": sam_id, "skill_id": "safety-readiness.kitchen-safety", "level": 2.0},
        )
        self.assertEqual(st_self, 403)

        # 6. Sam sends sign-off request to Maya (L4 peer) at 3.0; Maya resolves from her own session
        st, _, req_res = sam_client.request(
            "POST",
            "/api/signoff-requests",
            {"skill_id": "safety-readiness.kitchen-safety", "target_level": 3.0, "approver_id": maya_id},
        )
        self.assertEqual(st, 201)
        req_id = req_res["request"]["id"]

        st, _, _ = maya_client.request(
            "POST", "/api/auth/login", {"username": "maya", "password": "maya strong passphrase"}
        )
        self.assertEqual(st, 200)
        # Maya sees incoming peer request in /api/team AND cannot browse Sam's tree
        st, _, maya_team = maya_client.request("GET", "/api/team")
        self.assertEqual(st, 200)
        self.assertEqual(len(maya_team["incoming_peer_requests"]), 1)
        st_snoop, _, _ = maya_client.request("GET", f"/api/state?learner_id={sam_id}")
        self.assertEqual(st_snoop, 403)

        st, _, resolved = maya_client.request(
            "POST", f"/api/signoff-requests/{req_id}/resolve", {"action": "approve"}
        )
        self.assertEqual(st, 200)
        self.assertEqual(resolved["endorsement"]["approver_authority"], "peer")

        # 7. Manager Lee logs in, sees Sam in /api/team (zero mastery counts), endorses 3.0 -> unlocks cooking-nutrition!
        st, _, mgr_login = mgr_client.request(
            "POST", "/api/auth/login", {"username": "lee", "password": "lee strong passphrase"}
        )
        self.assertEqual(st, 200)
        self.assertEqual(mgr_login["default_view"], "team")

        st, _, lee_team = mgr_client.request("GET", "/api/team")
        self.assertEqual(st, 200)
        self.assertEqual([m["id"] for m in lee_team["members"]], [sam_id])
        st, _, mgr_end = mgr_client.request(
            "POST",
            "/api/endorsements",
            {"learner_id": sam_id, "skill_id": "safety-readiness.kitchen-safety", "level": 3.0},
        )
        self.assertEqual(st, 201)
        self.assertEqual(mgr_end["endorsement"]["approver_authority"], "line")
        self.assertEqual(mgr_end["skill"]["effective_level"], 3.0)

        # 8. Knowledge check submit + Manager review
        st, _, quiz = sam_client.request("GET", "/api/domains/cooking-nutrition/quiz")
        self.assertEqual(st, 200)
        first_q_sid = quiz["skill_checks"][0]["skill_id"]
        st, _, qsub = sam_client.request(
            "POST",
            "/api/domains/cooking-nutrition/quiz/submit",
            {"proposals": [{"skill_id": first_q_sid, "proposed_level": 4.0, "score": "3/3"}]},
        )
        self.assertEqual(st, 201)
        self.assertEqual(qsub["submission"]["proposals"][0]["proposed_level"], 2.0)
        sub_id = qsub["submission"]["id"]

        st, _, mgr_places = mgr_client.request("GET", "/api/admin/placements")
        self.assertEqual(st, 200)
        self.assertEqual(len(mgr_places["placements"]), 1)
        st, _, rev = mgr_client.request(
            "POST",
            f"/api/admin/placements/{sub_id}/review",
            {"decisions": [{"skill_id": first_q_sid, "approved_level": 2.0}]},
        )
        self.assertEqual(st, 200)
        self.assertEqual(rev["endorsements_created"], 1)

        # 9. Archive + Purge Maya -> Sam's peer endorsement stays with "Former member"!
        st, _, _ = admin_client.request("DELETE", f"/api/admin/users/{maya_id}")
        self.assertEqual(st, 200)
        st, _, purge_res = admin_client.request("POST", f"/api/admin/users/{maya_id}/purge")
        self.assertEqual(st, 200)
        self.assertTrue(purge_res["ok"])

        st, _, sam_after_purge = sam_client.request("GET", "/api/state")
        ks_after = next(s for s in sam_after_purge["skills"] if s["id"] == "safety-readiness.kitchen-safety")
        peer_ends = [e for e in ks_after["endorsements"] if e["approver_authority"] == "peer"]
        self.assertEqual(len(peer_ends), 1)
        self.assertIsNone(peer_ends[0]["approver_id"])
        self.assertEqual(peer_ends[0]["approver_name"], "Former member")

        # Security events endpoint returns audit trail
        st, _, sec_events = admin_client.request("GET", "/api/admin/security-events")
        self.assertEqual(st, 200)
        self.assertTrue(any(e["event"] == "user_purged" for e in sec_events["events"]))

        # Multi-provider OIDC bootstrap-status & provider-specific Google redirect
        with mock.patch.dict(
            os.environ,
            {
                "WC_OIDC_TENANT_ID": "t-1",
                "WC_OIDC_CLIENT_ID": "c-entra",
                "WC_OIDC_CLIENT_SECRET": "s-entra",
                "WC_GOOGLE_CLIENT_ID": "c-google",
                "WC_GOOGLE_CLIENT_SECRET": "s-google",
                "WC_GOOGLE_HOSTED_DOMAIN": "corp.example",
            },
        ):
            st_mp, _, bs_mp = admin_client.request("GET", "/api/auth/bootstrap-status")
            self.assertEqual(st_mp, 200)
            self.assertTrue(bs_mp["oidc_enabled"])
            self.assertEqual([p["id"] for p in bs_mp["oidc_providers"]], ["entra", "google"])
            st_gl, hdrs_gl, _ = admin_client.request("GET", "/api/auth/oidc/google/login")
            self.assertEqual(st_gl, 302)
            loc = hdrs_gl.get("location", "")
            self.assertTrue(loc.startswith("https://accounts.google.com/o/oauth2/v2/auth?"))
            self.assertIn("hd=corp.example", loc)
            self.assertIn("%2Fapi%2Fauth%2Foidc%2Fgoogle%2Fcallback", loc)

        # Logout clears cookie
        st, _, _ = sam_client.request("POST", "/api/auth/logout")
        self.assertEqual(st, 200)
        st, _, _ = sam_client.request("GET", "/api/auth/me")
        self.assertEqual(st, 401)

    def test_security_csrf_content_type_and_throttle_http(self) -> None:
        client = self._client()
        st, _, _ = client.request(
            "POST",
            "/api/auth/bootstrap",
            {
                "setup_token": "test-setup-token-123",
                "display_name": "Guide",
                "username": "guide",
                "password": "guide strong passphrase",
            },
        )
        self.assertEqual(st, 201)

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

        conn2 = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        conn2.request(
            "POST",
            "/api/auth/login",
            body=b'{"username": "guide", "password": "x"}',
            headers={"Content-Type": "text/plain"},
        )
        resp2 = conn2.getresponse()
        resp2.read()
        conn2.close()
        self.assertEqual(resp2.status, 415)

        for _ in range(4):
            s, _, _ = client.request("POST", "/api/auth/login", {"username": "guide", "password": "wrong password 123"})
            self.assertEqual(s, 401)
        s5, hdrs5, body5 = client.request("POST", "/api/auth/login", {"username": "guide", "password": "wrong password 123"})
        self.assertEqual(s5, 429)
        self.assertIn("retry-after", hdrs5)
        self.assertEqual(int(hdrs5["retry-after"]), 60)
        self.assertIn("wait", body5["error"].lower())

    def test_admin_backup_download_endpoint(self) -> None:
        anon_client = self._client()
        admin_client = self._client()
        member_client = self._client()

        st_unauth, _, _ = anon_client.request("GET", "/api/admin/backup")
        self.assertEqual(st_unauth, 401)

        st, _, _ = admin_client.request(
            "POST",
            "/api/auth/bootstrap",
            {
                "setup_token": "test-setup-token-123",
                "display_name": "Mom",
                "username": "mom",
                "password": "mom strong passphrase",
            },
        )
        self.assertEqual(st, 201)
        st, _, _ = admin_client.request(
            "POST",
            "/api/admin/users",
            {"display_name": "Sam", "username": "sam", "password": "sam strong passphrase"},
        )
        self.assertEqual(st, 201)

        st, _, _ = member_client.request(
            "POST", "/api/auth/login", {"username": "sam", "password": "sam strong passphrase"}
        )
        self.assertEqual(st, 200)
        st_forbidden, _, _ = member_client.request("GET", "/api/admin/backup")
        self.assertEqual(st_forbidden, 403)

        st_ok, hdrs, raw_zip = admin_client.request("GET", "/api/admin/backup", raw_bytes=True)
        self.assertEqual(st_ok, 200)
        self.assertEqual(hdrs.get("content-type"), "application/zip")
        disp = hdrs.get("content-disposition", "")
        self.assertRegex(disp, r'^attachment; filename="workcurriculum-backup-\d{8}-\d{6}\.zip"$')

        with zipfile.ZipFile(io.BytesIO(raw_zip), "r") as zf:
            self.assertIn("workcurriculum.db", zf.namelist())
            extracted_db = Path(self.tmpdir.name) / "restored_check.db"
            extracted_db.write_bytes(zf.read("workcurriculum.db"))

        check_conn = sqlite3.connect(str(extracted_db))
        try:
            user_names = {
                row[0] for row in check_conn.execute("SELECT display_name FROM users").fetchall()
            }
            self.assertEqual(user_names, {"Mom", "Sam"})
        finally:
            check_conn.close()

    @unittest.skipUnless(crypto.has_sqlcipher(), "sqlcipher3 required for encrypted HTTP test")
    def test_encrypted_http_backup_headers_and_pack_sync_gate(self) -> None:
        enc_root = Path(self.tmpdir.name) / "enc_http"
        data_dir = enc_root / "data"
        secrets_dir = enc_root / "secrets"
        data_dir.mkdir(parents=True)
        secrets_dir.mkdir(parents=True)

        db_key = crypto.generate_raw_key_file(secrets_dir / "wc_db_key")
        backup_key = crypto.generate_raw_key_file(secrets_dir / "wc_backup_key")
        enc_db_path = data_dir / "workcurriculum.db"

        env_base = {
            "WC_REQUIRE_ENCRYPTION": "1",
            "WC_DB_KEY_FILE": str(db_key),
            "WC_BACKUP_KEY_FILE": "",
            "WC_ALLOW_PACK_SYNC": "0",
            "TRUST_PROXY": "0",
            "WC_PUBLIC_ORIGIN": "",
            "WC_SETUP_TOKEN": "enc-setup-token-999",
        }
        with mock.patch.dict(os.environ, env_base, clear=False):
            enc_conn = db.init_db(db.get_connection(enc_db_path))
            local.ensure_setup_token(enc_conn, print_banner=False)
            enc_httpd = server.WorkCurriculumServer(
                ("127.0.0.1", 0),
                server.WorkCurriculumHandler,
                conn=enc_conn,
                public_dir=PUBLIC_DIR,
                packs_dir=REAL_PACKS_DIR,
            )
            enc_port = enc_httpd.server_address[1]
            t = threading.Thread(target=enc_httpd.serve_forever, daemon=True)
            t.start()
            try:
                cli = _HttpSession("127.0.0.1", enc_port)
                # Verify tightened CSP & baseline headers, and NO HSTS over plain HTTP even with spoofed proxy header.
                st_idx, hdrs_idx, _ = cli.request(
                    "GET", "/", headers={"X-Forwarded-Proto": "https"}, raw_bytes=True
                )
                self.assertEqual(st_idx, 200)
                self.assertIn("frame-ancestors 'none'", hdrs_idx.get("content-security-policy", ""))
                self.assertEqual(hdrs_idx.get("x-frame-options"), "DENY")
                self.assertEqual(hdrs_idx.get("cross-origin-opener-policy"), "same-origin")
                self.assertIn("camera=()", hdrs_idx.get("permissions-policy", ""))
                self.assertNotIn("strict-transport-security", hdrs_idx)

                # Bootstrap admin on encrypted DB.
                st, _, _ = cli.request(
                    "POST",
                    "/api/auth/bootstrap",
                    {
                        "setup_token": "enc-setup-token-999",
                        "display_name": "Encrypted Admin",
                        "username": "encadmin",
                        "password": "encrypted admin passphrase",
                    },
                )
                self.assertEqual(st, 201)

                # WC_ALLOW_PACK_SYNC=0 blocks external sync over HTTP with 403.
                st_sync, _, body_sync = cli.request("POST", "/api/admin/sync/check-all", {})
                self.assertEqual(st_sync, 403)
                self.assertIn("disabled", body_sync["error"].lower())

                # Without WC_BACKUP_KEY_FILE, encrypted backup fails closed with 503.
                st_503, _, body_503 = cli.request("GET", "/api/admin/backup")
                self.assertEqual(st_503, 503)
                self.assertIn("backup key", body_503["error"].lower())

                # With distinct WC_BACKUP_KEY_FILE + TRUST_PROXY=1 + X-Forwarded-Proto: https -> 200 encrypted zip + HSTS!
                with mock.patch.dict(
                    os.environ,
                    {"WC_BACKUP_KEY_FILE": str(backup_key), "TRUST_PROXY": "1"},
                    clear=False,
                ):
                    st_200, hdrs_200, raw_zip = cli.request(
                        "GET",
                        "/api/admin/backup",
                        headers={"X-Forwarded-Proto": "https"},
                        raw_bytes=True,
                    )
                self.assertEqual(st_200, 200)
                self.assertEqual(
                    hdrs_200.get("strict-transport-security"),
                    "max-age=31536000; includeSubDomains",
                )

                with zipfile.ZipFile(io.BytesIO(raw_zip), "r") as zf:
                    self.assertIn("workcurriculum.db", zf.namelist())
                    self.assertIn("backup-manifest.json", zf.namelist())
                    manifest = json.loads(zf.read("backup-manifest.json").decode("utf-8"))
                    self.assertTrue(manifest["encrypted"])
                    self.assertEqual(manifest["schema_version"], migrations.LATEST_VERSION)
                    out_db = enc_root / "downloaded_backup.db"
                    out_db.write_bytes(zf.read("workcurriculum.db"))

                self.assertFalse(crypto.is_plaintext_sqlite_file(out_db))
                # Fails with primary DB key
                with self.assertRaises(RuntimeError):
                    crypto.open_sqlcipher_connection(out_db, crypto.load_raw_key_hex(db_key))
                # Opens cleanly with backup key
                bconn = crypto.open_sqlcipher_connection(out_db, crypto.load_raw_key_hex(backup_key))
                try:
                    self.assertEqual(bconn.execute("PRAGMA user_version").fetchone()[0], migrations.LATEST_VERSION)
                    names = {r[0] for r in bconn.execute("SELECT display_name FROM users").fetchall()}
                    self.assertEqual(names, {"Encrypted Admin"})
                finally:
                    bconn.close()
            finally:
                enc_httpd.shutdown()
                enc_httpd.server_close()
                enc_conn.close()

    def test_m4_db_packs_import_and_clone_http_flow(self) -> None:
        admin_cli = self._client()
        self._bootstrap(admin_cli)

        # Create manager + two direct reports
        st, _, res_mgr = admin_cli.request(
            "POST",
            "/api/admin/users",
            {
                "display_name": "Line Mgr",
                "username": "linemgr",
                "password": "line manager passphrase",
            },
        )
        self.assertEqual(st, 201)
        mgr_id = res_mgr["user"]["id"]

        st, _, res_a = admin_cli.request(
            "POST",
            "/api/admin/users",
            {
                "display_name": "Member Alpha",
                "manager_id": mgr_id,
                "username": "alpha",
                "password": "member alpha passphrase",
            },
        )
        self.assertEqual(st, 201)
        alpha_id = res_a["user"]["id"]

        st, _, res_b = admin_cli.request(
            "POST",
            "/api/admin/users",
            {
                "display_name": "Member Beta",
                "manager_id": mgr_id,
                "username": "beta",
                "password": "member beta passphrase",
            },
        )
        self.assertEqual(st, 201)

        mgr_cli = self._client()
        st, _, _ = mgr_cli.request(
            "POST", "/api/auth/login", {"username": "linemgr", "password": "line manager passphrase"}
        )
        self.assertEqual(st, 200)

        alpha_cli = self._client()
        st, _, _ = alpha_cli.request(
            "POST", "/api/auth/login", {"username": "alpha", "password": "member alpha passphrase"}
        )
        self.assertEqual(st, 200)

        beta_cli = self._client()
        st, _, _ = beta_cli.request(
            "POST", "/api/auth/login", {"username": "beta", "password": "member beta passphrase"}
        )
        self.assertEqual(st, 200)

        # Clone a real catalog skill into Alpha's individual track via HTTP
        st, _, cloned = mgr_cli.request(
            "POST",
            "/api/curricula/db-packs/clone-skill",
            {
                "owner_user_id": alpha_id,
                "source_skill_id": "safety-readiness.kitchen-safety",
                "overrides": {
                    "name": "Alpha Tailored Safety",
                    "skill_type": "work_activity",
                    "work_context": ["Run weekly lab safety walkthrough"],
                },
            },
        )
        self.assertEqual(st, 201)
        cloned_sid = cloned["skill"]["id"]
        pack_id = cloned["pack"]["pack_id"]
        self.assertTrue(cloned_sid.startswith(f"ind-u{alpha_id}-"))
        self.assertFalse(cloned["skill"]["peer_mentorable"])

        # Optimistic concurrency 409 Conflict with current_revision over HTTP
        st_409, _, body_409 = mgr_cli.request(
            "PUT",
            f"/api/curricula/db-packs/{pack_id}",
            {"name": "Stale Update", "expected_revision": 99},
        )
        self.assertEqual(st_409, 409)
        self.assertEqual(body_409["current_revision"], cloned["revision"])

        # Alpha sees cloned skill in /api/state; Beta does NOT!
        st_a, _, state_a = alpha_cli.request("GET", "/api/state")
        self.assertEqual(st_a, 200)
        alpha_sids = {s["id"] for s in state_a["skills"]}
        self.assertIn(cloned_sid, alpha_sids)

        st_b, _, state_b = beta_cli.request("GET", "/api/state")
        self.assertEqual(st_b, 200)
        beta_sids = {s["id"] for s in state_b["skills"]}
        self.assertNotIn(cloned_sid, beta_sids)

        # Validate+preview import (commit=false) returns 200 without creating a pack
        imp_payload = {
            "scope": "shared_db",
            "assign_to": "org",
            "commit": False,
            "bundle": {
                "pack": {"id": "http-sec", "name": "HTTP Sec", "version": "1.0.0"},
                "domains": [
                    {
                        "id": "http-sec-d1",
                        "name": "AppSec",
                        "short_name": "AppSec",
                        "ring": 1,
                        "order": 1,
                        "description": "Application security.",
                    }
                ],
                "skills": [
                    {
                        "id": "http-sec-d1.threat-model",
                        "domain_id": "http-sec-d1",
                        "name": "Threat Modeling",
                        "summary": "Model threats cleanly.",
                        "order": 1,
                        "skill_type": "work_activity",
                        "work_context": ["Lead threat review for a new endpoint"],
                        "scale": {
                            "2.0": {"label": "Foundations", "criteria": ["Lists threat categories."]},
                            "3.0": {"label": "Entrusted", "criteria": ["Runs solo threat model."]},
                            "4.0": {"label": "Advanced", "criteria": ["Mentors team threat models."]},
                        },
                    }
                ],
            },
        }
        st_prev, _, prev_body = admin_cli.request("POST", "/api/curricula/import", imp_payload)
        self.assertEqual(st_prev, 200)
        self.assertTrue(prev_body["valid"])
        self.assertFalse(prev_body["committed"])

        st_comm, _, comm_body = admin_cli.request(
            "POST", "/api/curricula/import", dict(imp_payload, commit=True)
        )
        self.assertEqual(st_comm, 201)
        self.assertTrue(comm_body["committed"])
        self.assertEqual(comm_body["revision"], 1)


if __name__ == "__main__":
    unittest.main()
