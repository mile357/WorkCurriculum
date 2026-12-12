"""Unit tests for Milestone 3 Phase 3 operational & HTTP security hardening.

All handler tests run via a lightweight in-process HTTP harness (no TCP sockets)
so they execute cleanly and deterministically even inside restricted sandboxes.
"""

from __future__ import annotations

import email.message
import io
import json
import os
import re
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Dict, List, Optional, Tuple
from unittest import mock

import server
from lc_engine import db, org
from lc_engine.errors import ForbiddenError
from lc_engine.identity import sessions

ROOT_DIR = Path(__file__).resolve().parent.parent
PUBLIC_DIR = ROOT_DIR / "public"
REAL_PACKS_DIR = ROOT_DIR / "packs"


class _HarnessHandler(server.WorkCurriculumHandler):
    """Socket-free WorkCurriculumHandler harness capturing status, headers, and body."""

    def __init__(
        self,
        *,
        method: str,
        path: str,
        conn: Any,
        headers: Optional[Dict[str, str]] = None,
        body: bytes = b"",
        client_ip: str = "127.0.0.1",
    ) -> None:
        # Bypass BaseHTTPRequestHandler.__init__ (which expects a live socket).
        self.command = method
        self.path = path
        self.request_version = "HTTP/1.1"
        self.client_address = (client_ip, 54321)
        self.server = SimpleNamespace(
            conn=conn,
            public_dir=PUBLIC_DIR,
            packs_dir=REAL_PACKS_DIR,
        )
        msg = email.message.Message()
        for k, v in (headers or {}).items():
            msg[k] = v
        if body and "Content-Length" not in msg:
            msg["Content-Length"] = str(len(body))
        self.headers = msg
        self.rfile = io.BytesIO(body)
        self.wfile = io.BytesIO()
        self.sent_status: int = 0
        self.sent_headers: List[Tuple[str, str]] = []

    def send_response(self, code: int, message: Optional[str] = None) -> None:
        self.sent_status = int(code)
        self._req_status = int(code)
        req_id = getattr(self, "_req_id", None)
        if req_id:
            self.send_header("X-Request-Id", req_id)

    def send_header(self, keyword: str, value: str) -> None:
        self.sent_headers.append((keyword, value))

    def end_headers(self) -> None:
        return

    def dispatch(self) -> Tuple[int, Dict[str, List[str]], bytes]:
        self._handle_verb(self.command)
        hdr_map: Dict[str, List[str]] = {}
        for k, v in self.sent_headers:
            hdr_map.setdefault(k.lower(), []).append(v)
        return self.sent_status, hdr_map, self.wfile.getvalue()


class TestSecurityHeadersAndProxyHardening(unittest.TestCase):
    def setUp(self) -> None:
        self._tmpdir = tempfile.TemporaryDirectory()
        self.db_path = Path(self._tmpdir.name) / "ops_test.db"
        self.conn = db.init_db(db.get_connection(self.db_path))

    def tearDown(self) -> None:
        self.conn.close()
        self._tmpdir.cleanup()

    def _clean_env(self, **overrides: str) -> Dict[str, str]:
        env = dict(os.environ)
        for key in (
            "TRUST_PROXY",
            "WC_PUBLIC_ORIGIN",
            "WC_SECURE_COOKIES",
            "LC_SECURE_COOKIES",
            "WC_ALLOW_PACK_SYNC",
        ):
            env.pop(key, None)
        env.update(overrides)
        return env

    def _request(
        self,
        method: str,
        path: str,
        *,
        headers: Optional[Dict[str, str]] = None,
        json_body: Optional[Dict[str, Any]] = None,
    ) -> Tuple[int, Dict[str, List[str]], bytes]:
        hdrs = dict(headers or {})
        raw = b""
        if json_body is not None:
            raw = json.dumps(json_body).encode("utf-8")
            hdrs.setdefault("Content-Type", "application/json")
        handler = _HarnessHandler(
            method=method,
            path=path,
            conn=self.conn,
            headers=hdrs,
            body=raw,
        )
        return handler.dispatch()

    def test_csp_header_tightened_and_sent_on_html(self) -> None:
        self.assertIn("default-src 'self'", server.CSP_HEADER)
        self.assertIn("script-src 'self'", server.CSP_HEADER)
        self.assertIn("object-src 'none'", server.CSP_HEADER)
        self.assertIn("base-uri 'self'", server.CSP_HEADER)
        self.assertIn("form-action 'self'", server.CSP_HEADER)
        self.assertIn("frame-ancestors 'none'", server.CSP_HEADER)
        self.assertNotIn("frame-ancestors 'self'", server.CSP_HEADER)

        with mock.patch.dict(os.environ, self._clean_env(), clear=True):
            for html_path in ("/", "/index.html"):
                st, hdrs, _ = self._request("GET", html_path)
                self.assertEqual(st, 200)
                self.assertEqual(hdrs.get("content-security-policy"), [server.CSP_HEADER])
                self.assertEqual(hdrs.get("cache-control"), ["no-store"])
                self.assertEqual(hdrs.get("x-frame-options"), ["DENY"])

    def test_baseline_security_headers_and_no_hsts_over_plain_http(self) -> None:
        with mock.patch.dict(os.environ, self._clean_env(), clear=True):
            st, hdrs, raw = self._request("GET", "/api/health")
        self.assertEqual(st, 200)
        self.assertEqual(json.loads(raw.decode("utf-8")), {"ok": True})
        self.assertEqual(hdrs.get("x-content-type-options"), ["nosniff"])
        self.assertEqual(hdrs.get("x-frame-options"), ["DENY"])
        self.assertEqual(hdrs.get("referrer-policy"), ["same-origin"])
        self.assertEqual(hdrs.get("cross-origin-opener-policy"), ["same-origin"])
        self.assertEqual(
            hdrs.get("permissions-policy"),
            ["camera=(), microphone=(), geolocation=(), payment=(), usb=()"],
        )
        self.assertNotIn("strict-transport-security", hdrs)

    def test_hsts_emitted_only_for_verified_https(self) -> None:
        # 1. WC_PUBLIC_ORIGIN=https://... -> HSTS emitted
        with mock.patch.dict(
            os.environ,
            self._clean_env(WC_PUBLIC_ORIGIN="https://workcurriculum.internal"),
            clear=True,
        ):
            _, hdrs, _ = self._request("GET", "/api/health")
        self.assertEqual(
            hdrs.get("strict-transport-security"),
            ["max-age=31536000; includeSubDomains"],
        )

        # 2. WC_SECURE_COOKIES=1 -> HSTS emitted
        with mock.patch.dict(os.environ, self._clean_env(WC_SECURE_COOKIES="1"), clear=True):
            _, hdrs, _ = self._request("GET", "/api/health")
        self.assertEqual(
            hdrs.get("strict-transport-security"),
            ["max-age=31536000; includeSubDomains"],
        )

        # 3. TRUST_PROXY=1 + X-Forwarded-Proto: https -> HSTS emitted
        with mock.patch.dict(os.environ, self._clean_env(TRUST_PROXY="1"), clear=True):
            _, hdrs, _ = self._request(
                "GET", "/api/health", headers={"X-Forwarded-Proto": "https, http"}
            )
        self.assertEqual(
            hdrs.get("strict-transport-security"),
            ["max-age=31536000; includeSubDomains"],
        )

        # 4. TRUST_PROXY=0 (default) + spoofed X-Forwarded-Proto: https -> NO HSTS, NO Secure cookie!
        with mock.patch.dict(os.environ, self._clean_env(TRUST_PROXY="0"), clear=True):
            handler = _HarnessHandler(
                method="GET",
                path="/api/health",
                conn=self.conn,
                headers={"X-Forwarded-Proto": "https", "X-Forwarded-Host": "evil.example"},
            )
            self.assertFalse(handler._is_https_request())
            self.assertFalse(handler._use_secure_cookie())
            cookie_hdr = handler._session_cookie_header("tok123")[1]
            self.assertTrue(cookie_hdr.startswith("wc_session=tok123;"))
            self.assertNotIn("Secure", cookie_hdr)
            _, hdrs, _ = handler.dispatch()
            self.assertNotIn("strict-transport-security", hdrs)

        # 5. TRUST_PROXY=1 + X-Forwarded-Proto: https -> __Host-wc_session + Secure
        with mock.patch.dict(os.environ, self._clean_env(TRUST_PROXY="1"), clear=True):
            handler = _HarnessHandler(
                method="GET",
                path="/api/health",
                conn=self.conn,
                headers={"X-Forwarded-Proto": "https"},
            )
            self.assertTrue(handler._is_https_request())
            self.assertTrue(handler._use_secure_cookie())
            cookie_hdr = handler._session_cookie_header("tok123")[1]
            self.assertTrue(cookie_hdr.startswith("__Host-wc_session=tok123;"))
            self.assertIn("; Secure", cookie_hdr)

    def test_oidc_redirect_uri_proxy_and_public_origin_rules(self) -> None:
        # Prefers WC_PUBLIC_ORIGIN over Host and X-Forwarded-Host
        with mock.patch.dict(
            os.environ,
            self._clean_env(
                WC_PUBLIC_ORIGIN="https://wc.corp.internal/",
                TRUST_PROXY="1",
            ),
            clear=True,
        ):
            handler = _HarnessHandler(
                method="GET",
                path="/api/auth/oidc/login",
                conn=self.conn,
                headers={"Host": "127.0.0.1:8080", "X-Forwarded-Host": "spoof.example"},
            )
            self.assertEqual(
                handler._oidc_redirect_uri(),
                "https://wc.corp.internal/api/auth/oidc/callback",
            )

        # Without WC_PUBLIC_ORIGIN and TRUST_PROXY=0, ignores X-Forwarded-Host and X-Forwarded-Proto
        with mock.patch.dict(os.environ, self._clean_env(TRUST_PROXY="0"), clear=True):
            handler = _HarnessHandler(
                method="GET",
                path="/api/auth/oidc/login",
                conn=self.conn,
                headers={
                    "Host": "localhost:8080",
                    "X-Forwarded-Host": "attacker.example",
                    "X-Forwarded-Proto": "https",
                },
            )
            self.assertEqual(
                handler._oidc_redirect_uri(),
                "http://localhost:8080/api/auth/oidc/callback",
            )

        # Without WC_PUBLIC_ORIGIN and TRUST_PROXY=1, honors X-Forwarded-Host and X-Forwarded-Proto
        with mock.patch.dict(os.environ, self._clean_env(TRUST_PROXY="1"), clear=True):
            handler = _HarnessHandler(
                method="GET",
                path="/api/auth/oidc/login",
                conn=self.conn,
                headers={
                    "Host": "127.0.0.1:8080",
                    "X-Forwarded-Host": "wc.corp.internal",
                    "X-Forwarded-Proto": "https",
                },
            )
            self.assertEqual(
                handler._oidc_redirect_uri(),
                "https://wc.corp.internal/api/auth/oidc/callback",
            )

        # Rejects malformed/CRLF host headers by falling back cleanly
        with mock.patch.dict(os.environ, self._clean_env(TRUST_PROXY="1"), clear=True):
            handler = _HarnessHandler(
                method="GET",
                path="/api/auth/oidc/login",
                conn=self.conn,
                headers={
                    "Host": "bad/host",
                    "X-Forwarded-Host": "evil.example\r\nX-Injected: 1",
                },
            )
            self.assertEqual(
                handler._oidc_redirect_uri(),
                "http://127.0.0.1:8080/api/auth/oidc/callback",
            )

    def test_public_origin_validation_and_same_origin_checks(self) -> None:
        with mock.patch.dict(
            os.environ,
            self._clean_env(WC_PUBLIC_ORIGIN="  HTTPS://WorkCurriculum.Internal:8443/  "),
            clear=True,
        ):
            self.assertEqual(
                server.get_public_origin(), "https://workcurriculum.internal:8443"
            )
            cfg = server.validate_runtime_security_config()
            self.assertEqual(cfg["public_origin"], "https://workcurriculum.internal:8443")

        invalid_origins = [
            "ftp://workcurriculum.internal",
            "https://workcurriculum.internal/app",
            "https://workcurriculum.internal?foo=bar",
            "https://workcurriculum.internal#frag",
            "https://user:pass@workcurriculum.internal",
            "workcurriculum.internal",
            "https://workcurriculum.internal\r\nX-Bad: 1",
            "https://workcurriculum.internal:notaport",
        ]
        for bad in invalid_origins:
            with mock.patch.dict(
                os.environ, self._clean_env(WC_PUBLIC_ORIGIN=bad), clear=True
            ):
                with self.assertRaises(RuntimeError, msg=f"Expected rejection for {bad!r}"):
                    server.get_public_origin()
                with self.assertRaises(RuntimeError, msg=f"Expected config failure for {bad!r}"):
                    server.validate_runtime_security_config()

        # Exact Origin match enforced against WC_PUBLIC_ORIGIN
        with mock.patch.dict(
            os.environ,
            self._clean_env(WC_PUBLIC_ORIGIN="https://wc.corp.internal"),
            clear=True,
        ):
            ok_handler = _HarnessHandler(
                method="POST",
                path="/api/auth/logout",
                conn=self.conn,
                headers={"Origin": "https://wc.corp.internal"},
            )
            ok_handler._verify_same_origin()

            for bad_origin in (
                "http://wc.corp.internal",
                "https://evil.example",
                "null",
                "https://wc.corp.internal/extra",
                "https://wc.corp.internal\r\nX-Test: 1",
            ):
                bad_handler = _HarnessHandler(
                    method="POST",
                    path="/api/auth/logout",
                    conn=self.conn,
                    headers={"Origin": bad_origin},
                )
                with self.assertRaises(
                    ForbiddenError, msg=f"Expected ForbiddenError for Origin={bad_origin!r}"
                ):
                    bad_handler._verify_same_origin()

        # Default port normalization (:443 on https, :80 on http)
        with mock.patch.dict(
            os.environ,
            {"WC_PUBLIC_ORIGIN": "https://wc.corp.internal:443", "TRUST_PROXY": "1"},
            clear=True,
        ):
            self.assertEqual(server.get_public_origin(), "https://wc.corp.internal")
            norm_h = _HarnessHandler(
                method="POST",
                path="/api/auth/logout",
                conn=self.conn,
                headers={"Origin": "https://wc.corp.internal"},
            )
            norm_h._verify_same_origin()

        # Missing Host header must fail closed when WC_PUBLIC_ORIGIN is unset (HTTP/1.0 CSRF defense)
        with mock.patch.dict(os.environ, {"WC_PUBLIC_ORIGIN": "", "TRUST_PROXY": "0"}, clear=True):
            no_host_h = _HarnessHandler(
                method="POST",
                path="/api/auth/logout",
                conn=self.conn,
                headers={"Origin": "https://evil.example"},
            )
            with self.assertRaises(ForbiddenError):
                no_host_h._verify_same_origin()

        # Scheme downgrade (http Origin when HTTPS via TRUST_PROXY) must be rejected when WC_PUBLIC_ORIGIN unset
        with mock.patch.dict(os.environ, {"WC_PUBLIC_ORIGIN": "", "TRUST_PROXY": "1"}, clear=True):
            downgrade_h = _HarnessHandler(
                method="POST",
                path="/api/auth/logout",
                conn=self.conn,
                headers={
                    "Host": "wc.corp.internal",
                    "X-Forwarded-Proto": "https",
                    "Origin": "http://wc.corp.internal",
                },
            )
            with self.assertRaises(ForbiddenError):
                downgrade_h._verify_same_origin()

    def test_rightmost_xff_and_send_error_security_headers(self) -> None:
        from lc_engine.identity.throttle import extract_client_ip

        # Rightmost XFF prevents leftmost spoofing when a reverse proxy appends $remote_addr
        with mock.patch.dict(os.environ, {"TRUST_PROXY": "1"}, clear=True):
            self.assertEqual(
                extract_client_ip({"X-Forwarded-For": "spoofed-1.2.3.4, 10.20.30.40"}, "127.0.0.1"),
                "10.20.30.40",
            )
        with mock.patch.dict(os.environ, {"TRUST_PROXY": "0"}, clear=True):
            self.assertEqual(
                extract_client_ip({"X-Forwarded-For": "spoofed-1.2.3.4, 10.20.30.40"}, "127.0.0.1"),
                "127.0.0.1",
            )

        # send_error() emits JSON + security headers + custom Server string (never BaseHTTP HTML)
        with mock.patch.dict(os.environ, {"TRUST_PROXY": "1", "WC_PUBLIC_ORIGIN": ""}, clear=True):
            err_h = _HarnessHandler(
                method="PATCH",
                path="/api/health",
                conn=self.conn,
                headers={"X-Forwarded-Proto": "https"},
            )
            self.assertEqual(err_h.version_string(), "WorkCurriculum")
            err_h.send_error(501, "Unsupported method ('PATCH')")
            hdr_map: Dict[str, List[str]] = {}
            for k, v in err_h.sent_headers:
                hdr_map.setdefault(k.lower(), []).append(v)
            self.assertEqual(err_h.sent_status, 501)
            self.assertEqual(hdr_map["x-frame-options"][0], "DENY")
            self.assertEqual(hdr_map["cross-origin-opener-policy"][0], "same-origin")
            self.assertEqual(
                hdr_map["strict-transport-security"][0],
                "max-age=31536000; includeSubDomains",
            )
            parsed = json.loads(err_h.wfile.getvalue().decode("utf-8"))
            self.assertIn("error", parsed)

            # Malformed request line triggers send_error(400) before self.headers exists
            malformed = _HarnessHandler(
                method="GET",
                path="/",
                conn=self.conn,
            )
            del malformed.headers
            malformed.send_error(400, "Bad request syntax")
            self.assertEqual(malformed.sent_status, 400)
            mal_hdrs = {k.lower(): v for k, v in malformed.sent_headers}
            self.assertEqual(mal_hdrs["x-frame-options"], "DENY")
            self.assertNotIn("strict-transport-security", mal_hdrs)


class TestPackSyncGating(unittest.TestCase):
    def setUp(self) -> None:
        self._env_patch = mock.patch.dict(os.environ, {"WC_PBKDF2_ITERATIONS": "10000"})
        self._env_patch.start()
        self._tmpdir = tempfile.TemporaryDirectory()
        self.db_path = Path(self._tmpdir.name) / "sync_gate.db"
        self.conn = db.init_db(db.get_connection(self.db_path))
        self.admin = org.create_user(
            self.conn,
            display_name="Org Admin",
            is_super_admin=True,
            username="orgadmin",
            password="org admin passphrase",
        )
        self.admin_token = sessions.create_session(self.conn, self.admin["id"])

    def tearDown(self) -> None:
        self.conn.close()
        self._tmpdir.cleanup()
        self._env_patch.stop()

    def _authed_request(
        self,
        method: str,
        path: str,
        *,
        json_body: Optional[Dict[str, Any]] = None,
        with_cookie: bool = True,
    ) -> Tuple[int, Dict[str, List[str]], Dict[str, Any]]:
        hdrs: Dict[str, str] = {"Host": "127.0.0.1:8080"}
        if with_cookie:
            hdrs["Cookie"] = f"wc_session={self.admin_token}"
        raw = b""
        if json_body is not None:
            raw = json.dumps(json_body).encode("utf-8")
            hdrs["Content-Type"] = "application/json"
        handler = _HarnessHandler(
            method=method,
            path=path,
            conn=self.conn,
            headers=hdrs,
            body=raw,
        )
        st, resp_hdrs, body = handler.dispatch()
        return st, resp_hdrs, json.loads(body.decode("utf-8"))

    def test_is_pack_sync_allowed_parsing(self) -> None:
        env = dict(os.environ)
        env.pop("WC_ALLOW_PACK_SYNC", None)
        with mock.patch.dict(os.environ, env, clear=True):
            self.assertTrue(server.is_pack_sync_allowed())

        for val in ("0", "false", "FALSE", "no", "off", " 0 "):
            with mock.patch.dict(os.environ, {"WC_ALLOW_PACK_SYNC": val}):
                self.assertFalse(server.is_pack_sync_allowed(), f"Expected False for {val!r}")

        for val in ("1", "true", "yes", "on", ""):
            with mock.patch.dict(os.environ, {"WC_ALLOW_PACK_SYNC": val}):
                self.assertTrue(server.is_pack_sync_allowed(), f"Expected True for {val!r}")

    def test_route_table_declares_pack_sync_policy(self) -> None:
        expected_gated = {
            ("POST", "/api/admin/sync/sources"),
            ("POST", "/api/admin/sync/check-all"),
            ("POST", "/api/admin/sync/check"),
            ("POST", "/api/admin/sync/apply"),
            ("POST", "/api/admin/sync/inspect-repo"),
            ("POST", "/api/admin/sync/install-packs"),
        }
        actual_gated = {(r.method, r.template) for r in server.ROUTES if r.require_pack_sync}
        self.assertEqual(actual_gated, expected_gated)

        # Local curriculum & pack management routes must remain ungated
        for method, path in (
            ("GET", "/api/admin/curriculum"),
            ("PUT", "/api/admin/curriculum/override"),
            ("POST", "/api/admin/curriculum/custom-skill"),
            ("GET", "/api/admin/sync/sources"),
            ("POST", "/api/admin/packs/toggle"),
            ("POST", "/api/admin/packs/remove"),
        ):
            route, _ = server.resolve_route(method, path)
            self.assertIsNotNone(route)
            self.assertFalse(route.require_pack_sync, f"{method} {path} should stay allowed locally")

    def test_wc_allow_pack_sync_zero_blocks_all_github_sync_routes(self) -> None:
        sync_endpoints = [
            ("/api/admin/sync/sources", {"pack_id": "core", "repo_url": "https://github.com/org/repo"}),
            ("/api/admin/sync/check-all", {}),
            ("/api/admin/sync/check", {"pack_id": "core"}),
            ("/api/admin/sync/apply", {"sync_token": "tok"}),
            ("/api/admin/sync/inspect-repo", {"repo_url": "https://github.com/org/repo"}),
            ("/api/admin/sync/install-packs", {"session_token": "tok", "pack_ids": ["core"]}),
        ]
        with mock.patch.dict(os.environ, {"WC_ALLOW_PACK_SYNC": "0"}):
            with (
                mock.patch.object(server, "save_pack_source") as m_save,
                mock.patch.object(server, "check_all_github_syncs") as m_chk_all,
                mock.patch.object(server, "check_github_sync") as m_chk,
                mock.patch.object(server, "apply_github_sync") as m_apply,
                mock.patch.object(server, "inspect_github_repo") as m_insp,
                mock.patch.object(server, "install_packs_from_session") as m_inst,
            ):
                for path, payload in sync_endpoints:
                    # Unauthenticated still returns 401 (auth runs before policy flag)
                    st_unauth, _, _ = self._authed_request(
                        "POST", path, json_body=payload, with_cookie=False
                    )
                    self.assertEqual(st_unauth, 401, f"Expected 401 unauth for {path}")

                    # Authenticated Super Admin gets 403 before touching lc_engine.sync
                    st, _, body = self._authed_request("POST", path, json_body=payload)
                    self.assertEqual(st, 403, f"Expected 403 for {path}")
                    self.assertIn("WC_ALLOW_PACK_SYNC=0", body["error"])

                for fn in (m_save, m_chk_all, m_chk, m_apply, m_insp, m_inst):
                    fn.assert_not_called()

            # Read-only sync source list, /api/auth/me, and local curriculum still work
            st_me, _, me_body = self._authed_request("GET", "/api/auth/me")
            self.assertEqual(st_me, 200)
            self.assertFalse(me_body["pack_sync_allowed"])

            st_src, _, src_body = self._authed_request("GET", "/api/admin/sync/sources")
            self.assertEqual(st_src, 200)
            self.assertFalse(src_body["pack_sync_allowed"])
            self.assertIsInstance(src_body["sources"], list)

            st_cur, _, cur_body = self._authed_request("GET", "/api/admin/curriculum")
            self.assertEqual(st_cur, 200)
            self.assertIn("domains", cur_body)


class TestContainerAndCiHardeningArtifacts(unittest.TestCase):
    def test_requirements_pins_sqlcipher3(self) -> None:
        req = (ROOT_DIR / "requirements.txt").read_text(encoding="utf-8")
        self.assertRegex(req, r"(?m)^sqlcipher3==0\.6\.5\s*$")

    def test_dockerfile_hardening(self) -> None:
        df = (ROOT_DIR / "Dockerfile").read_text(encoding="utf-8")
        # Non-floating patch version base image (not python:3.12-slim or latest)
        self.assertRegex(df, r"(?m)^FROM python:3\.12\.\d+-slim-bookworm\b")
        self.assertNotIn("FROM python:3.12-slim\n", df)
        self.assertIn("pip install --no-cache-dir -r /app/requirements.txt", df)
        self.assertIn("import sqlcipher3", df)
        self.assertIn("WC_REQUIRE_ENCRYPTION=1", df)
        self.assertIn("WC_ALLOW_PACK_SYNC=0", df)
        self.assertIn("WC_DB_KEY_FILE=/run/secrets/wc_db_key", df)
        self.assertIn("WC_BACKUP_KEY_FILE=/run/secrets/wc_backup_key", df)
        self.assertIn("WC_BACKUP_DIR=/app/backups", df)
        self.assertIn("chmod 0700 /app/data /app/backups", df)
        self.assertRegex(df, r"(?m)^USER appuser\s*$")
        self.assertIn("HEALTHCHECK", df)
        self.assertIn("http://127.0.0.1:8080/api/health", df)

    def test_docker_compose_hardening(self) -> None:
        dc = (ROOT_DIR / "docker-compose.yml").read_text(encoding="utf-8")
        self.assertRegex(dc, r"(?m)^\s*read_only:\s*true\s*$")
        self.assertIn("tmpfs:", dc)
        self.assertIn("/tmp:rw,noexec,nosuid,size=64m", dc)
        self.assertIn("cap_drop:", dc)
        self.assertRegex(dc, r"(?m)^\s*-\s*ALL\s*$")
        self.assertIn("no-new-privileges:true", dc)
        self.assertIn('"127.0.0.1:8080:8080"', dc)
        self.assertNotRegex(dc, r'(?m)^\s*-\s*"8080:8080"\s*$')
        self.assertIn("secrets:", dc)
        self.assertIn("wc_db_key", dc)
        self.assertIn("wc_backup_key", dc)
        self.assertIn("WC_REQUIRE_ENCRYPTION", dc)
        self.assertIn("WC_ALLOW_PACK_SYNC", dc)
        self.assertIn("TRUST_PROXY", dc)
        self.assertIn("WC_PUBLIC_ORIGIN", dc)
        self.assertIn("workcurriculum_backups:/app/backups", dc)

    def test_ci_workflow_and_deployment_docs_exist(self) -> None:
        ci_path = ROOT_DIR / ".github" / "workflows" / "ci.yml"
        self.assertTrue(ci_path.is_file(), "Missing .github/workflows/ci.yml")
        ci = ci_path.read_text(encoding="utf-8")
        self.assertIn("requirements.txt", ci)
        self.assertIn("unittest discover -s tests", ci)
        self.assertIn("scripts/validate_packs.py --strict-v2", ci)
        self.assertIn("scripts/backup_db.py", ci)
        self.assertIn("scripts/restore_backup.py", ci)
        self.assertIn("scripts/rekey.py", ci)

        deploy_path = ROOT_DIR / "docs" / "DEPLOYMENT.md"
        self.assertTrue(deploy_path.is_file(), "Missing docs/DEPLOYMENT.md")
        deploy = deploy_path.read_text(encoding="utf-8")
        self.assertIn("X-Forwarded-Proto", deploy)
        self.assertIn("scripts/rekey.py", deploy)
        self.assertIn("scripts/backup_db.py", deploy)
        self.assertIn("scripts/restore_backup.py", deploy)
        self.assertIn("--encrypt-plaintext", deploy)


if __name__ == "__main__":
    unittest.main()
