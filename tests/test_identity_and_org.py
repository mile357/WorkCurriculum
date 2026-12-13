"""Tests for workplace identity (passwords, PBKDF2, throttle, TOTP, OIDC, sessions, setup token), org hierarchy, CSV import, and purge."""

from __future__ import annotations

import base64
import json
import os
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

from lc_engine import audit_log, db, ledger, org
from lc_engine.errors import AuthError, ConflictError, ForbiddenError, RateLimitError, ValidationError
from lc_engine.identity import local, oidc, sessions, throttle
from scripts import create_admin


def _fake_jwt(claims: dict) -> str:
    hdr = base64.urlsafe_b64encode(b'{"alg":"RS256","typ":"JWT"}').rstrip(b"=").decode("ascii")
    pay = base64.urlsafe_b64encode(json.dumps(claims).encode("utf-8")).rstrip(b"=").decode("ascii")
    return f"{hdr}.{pay}.fakesig"


def _simple_catalog():
    scale = {
        "2.0": {"label": "Foundational", "criteria": ["Basics"]},
        "3.0": {"label": "Proficient", "criteria": ["Independent"]},
        "4.0": {"label": "Advanced", "criteria": ["Mentors"]},
    }
    return {
        "packs": {"core": {"id": "core", "name": "Core", "version": "1.0.0"}},
        "trees": [{"id": "core", "name": "Core", "pack_ids": ["core"], "domain_ids": ["d1"]}],
        "domains": {"d1": {"id": "d1", "name": "D1", "short_name": "D1", "ring": 1, "order": 1, "unlock_rules": None}},
        "skills": {
            "d1.s1": {"id": "d1.s1", "domain_id": "d1", "pack_id": "core", "name": "Skill 1", "summary": "S1", "order": 1, "unlock_rules": None, "scale": scale}
        },
        "quizzes": {},
        "icons": {},
    }


class TestIdentityAndOrg(unittest.TestCase):
    def setUp(self) -> None:
        self._env_patch = mock.patch.dict(os.environ, {"WC_PBKDF2_ITERATIONS": "10000"})
        self._env_patch.start()
        self.tmpdir = tempfile.TemporaryDirectory()
        self.db_path = Path(self.tmpdir.name) / "ident_org.db"
        self.conn = db.init_db(db.get_connection(self.db_path))

    def tearDown(self) -> None:
        self.conn.close()
        self.tmpdir.cleanup()
        self._env_patch.stop()

    def test_setup_token_bootstrap_and_cli_admin_reset(self) -> None:
        # Auto-generated setup token when users table is empty
        generated = local.ensure_setup_token(self.conn, print_banner=False)
        self.assertIsNotNone(generated)
        self.assertFalse(local.verify_setup_token(self.conn, "wrong-token"))
        self.assertTrue(local.verify_setup_token(self.conn, generated))

        # Invalid setup token rejected with 401
        with self.assertRaises(AuthError):
            local.bootstrap_super_admin(
                self.conn, "bad-token", "Admin User", "admin", "correct horse battery staple"
            )

        # Valid bootstrap creates Super Admin + local credentials + consumes setup token
        admin, sess_tok = local.bootstrap_super_admin(
            self.conn, generated, "Chris Lee", "chris.lee", "correct horse battery staple", email="chris@corp.example"
        )
        self.assertTrue(admin["is_super_admin"])
        self.assertTrue(admin["has_local_credentials"])
        self.assertIsNotNone(sessions.get_session_user(self.conn, sess_tok))
        self.assertFalse(local.verify_setup_token(self.conn, generated))

        # Second bootstrap fails with ConflictError
        with self.assertRaises(ConflictError):
            local.bootstrap_super_admin(
                self.conn, generated, "Other", "other", "another strong passphrase"
            )

        # CLI create_admin creates a second admin and resets password + revokes sessions
        rc = create_admin.main(
            ["--username", "breakglass", "--display-name", "Break Glass", "--password", "break glass passphrase 99", "--db", str(self.db_path)]
        )
        self.assertEqual(rc, 0)
        res = local.login_with_password(self.conn, "breakglass", "break glass passphrase 99")
        self.assertTrue(res["user"]["is_super_admin"])
        self.assertTrue(res["mfa_setup_recommended"])

    def test_password_policy_nist_800_63b4_and_pbkdf2_hashing(self) -> None:
        for bad in ("short", "12345678901", "12345678901234", "password123456", "aaaaaaaaaaaaaaa", "               "):
            with self.assertRaises(ValidationError):
                local.validate_password(bad)
        # 13-char passphrase is rejected for single-factor, allowed once MFA is enabled (12+ chars).
        with self.assertRaises(ValidationError):
            local.validate_password("correct horse", has_mfa=False)
        self.assertEqual(local.validate_password("correct horse", has_mfa=True), "correct horse")
        # Passphrases with lowercase spaces >= 15 chars MUST succeed (no arbitrary symbol/upper rules!)
        good = local.validate_password("correct horse battery")
        h = local.hash_password(good)
        self.assertTrue(h.startswith("pbkdf2_sha256$10000$"))
        self.assertTrue(local.verify_password(good, h))
        self.assertFalse(local.verify_password("wrong passphrase", h))

    def test_atomic_throttle_no_oracle_and_concurrent_safety(self) -> None:
        local.bootstrap_super_admin(
            self.conn,
            local.ensure_setup_token(self.conn, print_banner=False),
            "Admin",
            "alice",
            "alice strong passphrase",
        )
        fake_now = [1_750_000_000.0]
        orig_clock = throttle._CLOCK
        throttle._CLOCK = lambda: fake_now[0]
        try:
            # No 404 vs 401 oracle: missing username and wrong password both raise AuthError("Invalid credentials.")
            with self.assertRaises(AuthError) as missing_ctx:
                local.login_with_password(self.conn, "nobody", "wrong password 123", client_ip="10.0.0.1")
            with self.assertRaises(AuthError) as wrong_ctx:
                local.login_with_password(self.conn, "alice", "wrong password 123", client_ip="10.0.0.2")
            self.assertEqual(str(missing_ctx.exception), str(wrong_ctx.exception))

            throttle.reset_auth_throttle(self.conn)
            # 4 wrong tries -> 401, 5th wrong try -> 429 (60s), 6th even with right pw -> 429
            for _ in range(4):
                with self.assertRaises(AuthError):
                    local.login_with_password(self.conn, "alice", "wrong password 123", client_ip="10.0.0.5")
            with self.assertRaises(RateLimitError) as rl:
                local.login_with_password(self.conn, "alice", "wrong password 123", client_ip="10.0.0.5")
            self.assertEqual(rl.exception.retry_after, 60)

            with self.assertRaises(RateLimitError):
                local.login_with_password(self.conn, "alice", "alice strong passphrase", client_ip="10.0.0.5")

            # Persists across reconnect
            self.conn.close()
            self.conn = db.init_db(db.get_connection(self.db_path))
            fake_now[0] += 10.0
            with self.assertRaises(RateLimitError) as rl2:
                local.login_with_password(self.conn, "alice", "alice strong passphrase", client_ip="10.0.0.5")
            self.assertEqual(rl2.exception.retry_after, 50)

            # After cooldown expires, valid login succeeds and clears throttle
            fake_now[0] += 60.0
            ok = local.login_with_password(self.conn, "alice", "alice strong passphrase", client_ip="10.0.0.5")
            self.assertEqual(ok["user"]["display_name"], "Admin")

            # Concurrency test: 10 threads hammering at once cannot get > 4 AuthErrors before RateLimitError
            throttle.reset_auth_throttle(self.conn)
            outcomes = []
            lock = threading.Lock()

            def _attempt():
                try:
                    local.login_with_password(self.conn, "alice", "wrong password 123", client_ip="10.0.0.9")
                except RateLimitError:
                    with lock:
                        outcomes.append("429")
                except AuthError:
                    with lock:
                        outcomes.append("401")

            threads = [threading.Thread(target=_attempt) for _ in range(10)]
            for t in threads:
                t.start()
            for t in threads:
                t.join()
            self.assertEqual(outcomes.count("401"), 4)
            self.assertEqual(outcomes.count("429"), 6)
        finally:
            throttle._CLOCK = orig_clock

    def test_totp_enrollment_replay_protection_recovery_and_admin_guard(self) -> None:
        admin, _ = local.bootstrap_super_admin(
            self.conn,
            local.ensure_setup_token(self.conn, print_banner=False),
            "Admin",
            "admin",
            "admin strong passphrase",
        )
        member = org.create_user(
            self.conn,
            "Member",
            username="member",
            password="member strong passphrase",
        )
        fake_now = [1_750_000_020.0]
        orig_clock = local._TOTP_CLOCK
        local._TOTP_CLOCK = lambda: fake_now[0]
        try:
            # Admin enrolls TOTP
            setup = local.begin_totp_setup(self.conn, admin["id"])
            self.assertTrue(setup["otpauth_uri"].startswith("otpauth://totp/WorkCurriculum:admin"))
            step = int(fake_now[0] // 30)
            code_now = local.compute_totp_code(setup["secret"], step)
            recovery_codes = local.enable_totp(self.conn, admin["id"], setup["secret"], code_now)
            self.assertEqual(len(recovery_codes), 10)

            # Local-only Super Admin cannot disable TOTP
            with self.assertRaises(ForbiddenError):
                local.disable_totp(
                    self.conn,
                    admin["id"],
                    "admin strong passphrase",
                    local.compute_totp_code(setup["secret"], step + 1),
                )

            # Login triggers MFA step
            login_res = local.login_with_password(self.conn, "admin", "admin strong passphrase")
            self.assertTrue(login_res["mfa_required"])
            mfa_tok = login_res["mfa_token"]

            # Replay of same step rejected!
            with self.assertRaises(AuthError):
                local.verify_mfa_challenge(self.conn, mfa_tok, code_now)

            # Next step succeeds
            fake_now[0] += 30.0
            code_next = local.compute_totp_code(setup["secret"], step + 1)
            user_after, sess_tok = local.verify_mfa_challenge(self.conn, mfa_tok, code_next)
            self.assertEqual(user_after["id"], admin["id"])
            self.assertIsNotNone(sessions.get_session_user(self.conn, sess_tok))

            # Single-use recovery code works once and is consumed
            login_res2 = local.login_with_password(self.conn, "admin", "admin strong passphrase")
            user_rec, _ = local.verify_mfa_challenge(self.conn, login_res2["mfa_token"], recovery_codes[0])
            self.assertEqual(user_rec["id"], admin["id"])
            login_res3 = local.login_with_password(self.conn, "admin", "admin strong passphrase")
            with self.assertRaises(AuthError):
                local.verify_mfa_challenge(self.conn, login_res3["mfa_token"], recovery_codes[0])

            # Member CAN disable TOTP with password + valid code
            m_setup = local.begin_totp_setup(self.conn, member["id"])
            m_step = int(fake_now[0] // 30)
            local.enable_totp(
                self.conn, member["id"], m_setup["secret"], local.compute_totp_code(m_setup["secret"], m_step)
            )
            fake_now[0] += 30.0
            local.disable_totp(
                self.conn,
                member["id"],
                "member strong passphrase",
                local.compute_totp_code(m_setup["secret"], m_step + 1),
            )
            self.assertFalse(org.get_user_by_id(self.conn, member["id"])["totp_enabled"])
        finally:
            local._TOTP_CLOCK = orig_clock

    def test_entra_oidc_pkce_claim_validation_and_immutable_oid_pinning(self) -> None:
        # Pre-create user with email (different display_name permitted)
        alice = org.create_user(self.conn, "Alice Smith", email="alice@corp.example")
        env = {
            "WC_OIDC_TENANT_ID": "tenant-123",
            "WC_OIDC_CLIENT_ID": "client-abc",
            "WC_OIDC_CLIENT_SECRET": "secret-xyz",
        }
        orig_clock = oidc._CLOCK
        now = 1_750_000_000.0
        oidc._CLOCK = lambda: now
        try:
            with mock.patch.dict(os.environ, env):
                self.assertTrue(oidc.is_oidc_enabled())
                auth_url = oidc.start_oidc_login(self.conn, "https://learn.corp.example/api/auth/oidc/callback")
                self.assertIn("code_challenge_method=S256", auth_url)
                self.assertIn("response_mode=query", auth_url)
                # Extract state & nonce from DB
                st_row = self.conn.execute("SELECT state, nonce, code_verifier FROM oidc_auth_states").fetchone()
                state_val, nonce_val, verifier_val = st_row["state"], st_row["nonce"], st_row["code_verifier"]

                def _mock_fetcher(url, form):
                    self.assertEqual(url, "https://login.microsoftonline.com/tenant-123/oauth2/v2.0/token")
                    self.assertEqual(form["code_verifier"], verifier_val)
                    return {
                        "id_token": _fake_jwt(
                            {
                                "iss": "https://login.microsoftonline.com/tenant-123/v2.0",
                                "aud": "client-abc",
                                "tid": "tenant-123",
                                "oid": "oid-immutable-001",
                                "email": "ALICE@corp.example",
                                "nonce": nonce_val,
                                "exp": now + 600,
                                "nbf": now - 10,
                            }
                        )
                    }

                user, tok = oidc.complete_oidc_callback(
                    self.conn,
                    code="auth-code-1",
                    state=state_val,
                    redirect_uri="https://learn.corp.example/api/auth/oidc/callback",
                    token_fetcher=_mock_fetcher,
                )
                self.assertEqual(user["id"], alice["id"])
                self.assertEqual(sessions.get_session_user(self.conn, tok)["auth_method"], "entra")

                # State is single-use: replaying fails
                with self.assertRaises(AuthError):
                    oidc.complete_oidc_callback(
                        self.conn, "auth-code-1", state_val, "https://learn.corp.example/api/auth/oidc/callback", _mock_fetcher
                    )

                # Even if Alice's email later changes, login STILL resolves via immutable (tid:oid)!
                org.update_user(self.conn, alice["id"], email="alice.new@corp.example")
                oidc.start_oidc_login(self.conn, "https://learn.corp.example/api/auth/oidc/callback")
                st_row2 = self.conn.execute("SELECT state, nonce FROM oidc_auth_states").fetchone()
                user2, _ = oidc.complete_oidc_callback(
                    self.conn,
                    code="auth-code-2",
                    state=st_row2["state"],
                    redirect_uri="https://learn.corp.example/api/auth/oidc/callback",
                    token_fetcher=lambda _u, _f: {
                        "id_token": _fake_jwt(
                            {
                                "iss": "https://login.microsoftonline.com/tenant-123/v2.0",
                                "aud": "client-abc",
                                "tid": "tenant-123",
                                "oid": "oid-immutable-001",
                                "email": "recycled@corp.example",
                                "nonce": st_row2["nonce"],
                                "exp": now + 600,
                            }
                        )
                    },
                )
                self.assertEqual(user2["id"], alice["id"])

                # Wrong tenant or wrong nonce rejected
                oidc.start_oidc_login(self.conn, "https://learn.corp.example/api/auth/oidc/callback")
                st_row3 = self.conn.execute("SELECT state, nonce FROM oidc_auth_states").fetchone()
                with self.assertRaises(AuthError):
                    oidc.complete_oidc_callback(
                        self.conn,
                        code="c3",
                        state=st_row3["state"],
                        redirect_uri="https://learn.corp.example/api/auth/oidc/callback",
                        token_fetcher=lambda _u, _f: {
                            "id_token": _fake_jwt(
                                {
                                    "iss": "https://login.microsoftonline.com/tenant-123/v2.0",
                                    "aud": "client-abc",
                                    "tid": "wrong-tenant",
                                    "oid": "oid-immutable-001",
                                    "nonce": st_row3["nonce"],
                                    "exp": now + 600,
                                }
                            )
                        },
                    )
        finally:
            oidc._CLOCK = orig_clock

    def test_multi_provider_oidc_entra_google_generic_and_mixup_defense(self) -> None:
        alice = org.create_user(self.conn, "Alice Multi", email="alice@corp.example")
        env = {
            "WC_OIDC_TENANT_ID": "tenant-123",
            "WC_OIDC_CLIENT_ID": "entra-client",
            "WC_OIDC_CLIENT_SECRET": "entra-secret",
            "WC_GOOGLE_CLIENT_ID": "google-client.apps.googleusercontent.com",
            "WC_GOOGLE_CLIENT_SECRET": "google-secret",
            "WC_GOOGLE_HOSTED_DOMAIN": "corp.example",
            "WC_GENERIC_OIDC_CLIENT_ID": "okta-client",
            "WC_GENERIC_OIDC_CLIENT_SECRET": "okta-secret",
            "WC_GENERIC_OIDC_ISSUER": "https://corp.okta.com/oauth2/default",
            "WC_GENERIC_OIDC_AUTHORIZE_URL": "https://corp.okta.com/oauth2/default/v1/authorize",
            "WC_GENERIC_OIDC_TOKEN_URL": "https://corp.okta.com/oauth2/default/v1/token",
            "WC_GENERIC_OIDC_LABEL": "Okta",
        }
        orig_clock = oidc._CLOCK
        now = 1_750_000_000.0
        oidc._CLOCK = lambda: now
        try:
            with mock.patch.dict(os.environ, env, clear=False):
                providers = oidc.list_enabled_oidc_providers()
                self.assertEqual([p["id"] for p in providers], ["entra", "google", "oidc"])
                self.assertEqual([p["label"] for p in providers], ["Microsoft", "Google", "Okta"])

                # 1. Google login: URL includes PKCE S256 & hd hint; links immutable sub to Alice
                g_redir = "https://learn.corp.example/api/auth/oidc/google/callback"
                g_url = oidc.start_oidc_login(self.conn, g_redir, provider="google")
                self.assertTrue(g_url.startswith("https://accounts.google.com/o/oauth2/v2/auth?"))
                self.assertIn("hd=corp.example", g_url)
                self.assertIn("code_challenge_method=S256", g_url)
                g_row = self.conn.execute(
                    "SELECT state, provider, nonce, code_verifier FROM oidc_auth_states WHERE provider = 'google'"
                ).fetchone()
                self.assertIsNotNone(g_row)

                # Cross-provider mix-up attack: submitting Google state to Entra callback MUST fail & burn state
                with self.assertRaises(AuthError):
                    oidc.complete_oidc_callback(
                        self.conn,
                        code="mixup-code",
                        state=g_row["state"],
                        redirect_uri="https://learn.corp.example/api/auth/oidc/entra/callback",
                        provider="entra",
                        token_fetcher=lambda _u, _f: self.fail("Token endpoint must not be called on provider mismatch"),
                    )
                self.assertIsNone(
                    self.conn.execute("SELECT 1 FROM oidc_auth_states WHERE state = ?", (g_row["state"],)).fetchone()
                )

                # Reject Google account with wrong/missing hd (personal Gmail)
                oidc.start_oidc_login(self.conn, g_redir, provider="google")
                g_bad_hd = self.conn.execute(
                    "SELECT state, nonce FROM oidc_auth_states WHERE provider = 'google'"
                ).fetchone()
                with self.assertRaises(AuthError):
                    oidc.complete_oidc_callback(
                        self.conn,
                        code="g-bad-hd",
                        state=g_bad_hd["state"],
                        redirect_uri=g_redir,
                        provider="google",
                        token_fetcher=lambda _u, _f: {
                            "id_token": _fake_jwt(
                                {
                                    "iss": "https://accounts.google.com",
                                    "aud": "google-client.apps.googleusercontent.com",
                                    "sub": "google-sub-999",
                                    "email": "alice@corp.example",
                                    "email_verified": True,
                                    "hd": "evil.example",
                                    "nonce": g_bad_hd["nonce"],
                                    "exp": now + 600,
                                }
                            )
                        },
                    )

                # Reject Google account with email_verified != True
                oidc.start_oidc_login(self.conn, g_redir, provider="google")
                g_unver = self.conn.execute(
                    "SELECT state, nonce FROM oidc_auth_states WHERE provider = 'google'"
                ).fetchone()
                with self.assertRaises(AuthError):
                    oidc.complete_oidc_callback(
                        self.conn,
                        code="g-unver",
                        state=g_unver["state"],
                        redirect_uri=g_redir,
                        provider="google",
                        token_fetcher=lambda _u, _f: {
                            "id_token": _fake_jwt(
                                {
                                    "iss": "https://accounts.google.com",
                                    "aud": "google-client.apps.googleusercontent.com",
                                    "sub": "google-sub-001",
                                    "email": "alice@corp.example",
                                    "email_verified": False,
                                    "hd": "corp.example",
                                    "nonce": g_unver["nonce"],
                                    "exp": now + 600,
                                }
                            )
                        },
                    )

                # Valid Google Workspace login pins ('google', 'google-sub-001') to Alice
                oidc.start_oidc_login(self.conn, g_redir, provider="google")
                g_ok = self.conn.execute(
                    "SELECT state, nonce FROM oidc_auth_states WHERE provider = 'google'"
                ).fetchone()
                u_google, tok_google = oidc.complete_oidc_callback(
                    self.conn,
                    code="g-ok",
                    state=g_ok["state"],
                    redirect_uri=g_redir,
                    provider="google",
                    token_fetcher=lambda url, _f: (
                        self.assertEqual(url, "https://oauth2.googleapis.com/token")
                        or {
                            "id_token": _fake_jwt(
                                {
                                    "iss": "https://accounts.google.com",
                                    "aud": "google-client.apps.googleusercontent.com",
                                    "sub": "google-sub-001",
                                    "email": "alice@corp.example",
                                    "email_verified": True,
                                    "hd": "corp.example",
                                    "nonce": g_ok["nonce"],
                                    "exp": now + 600,
                                }
                            )
                        }
                    ),
                )
                self.assertEqual(u_google["id"], alice["id"])
                self.assertTrue(u_google["sso_linked"])
                self.assertEqual(sessions.get_session_user(self.conn, tok_google)["auth_method"], "google")

                # 2. Same user (Alice) ALSO links Microsoft Entra ID simultaneously!
                e_redir = "https://learn.corp.example/api/auth/oidc/entra/callback"
                oidc.start_oidc_login(self.conn, e_redir, provider="entra")
                e_ok = self.conn.execute(
                    "SELECT state, nonce FROM oidc_auth_states WHERE provider = 'entra'"
                ).fetchone()
                u_entra, tok_entra = oidc.complete_oidc_callback(
                    self.conn,
                    code="e-ok",
                    state=e_ok["state"],
                    redirect_uri=e_redir,
                    provider="entra",
                    token_fetcher=lambda _u, _f: {
                        "id_token": _fake_jwt(
                            {
                                "iss": "https://login.microsoftonline.com/tenant-123/v2.0",
                                "aud": "entra-client",
                                "tid": "tenant-123",
                                "oid": "entra-oid-001",
                                "email": "alice@corp.example",
                                "nonce": e_ok["nonce"],
                                "exp": now + 600,
                            }
                        )
                    },
                )
                self.assertEqual(u_entra["id"], alice["id"])
                self.assertTrue(u_entra["entra_linked"])
                self.assertTrue(u_entra["sso_linked"])
                self.assertEqual(sessions.get_session_user(self.conn, tok_entra)["auth_method"], "entra")

                # 3. Same user ALSO links Generic OIDC (Okta)
                o_redir = "https://learn.corp.example/api/auth/oidc/oidc/callback"
                oidc.start_oidc_login(self.conn, o_redir, provider="oidc")
                o_ok = self.conn.execute(
                    "SELECT state, nonce FROM oidc_auth_states WHERE provider = 'oidc'"
                ).fetchone()
                u_okta, tok_okta = oidc.complete_oidc_callback(
                    self.conn,
                    code="o-ok",
                    state=o_ok["state"],
                    redirect_uri=o_redir,
                    provider="oidc",
                    token_fetcher=lambda url, _f: (
                        self.assertEqual(url, "https://corp.okta.com/oauth2/default/v1/token")
                        or {
                            "id_token": _fake_jwt(
                                {
                                    "iss": "https://corp.okta.com/oauth2/default",
                                    "aud": "okta-client",
                                    "sub": "okta-sub-001",
                                    "email": "alice@corp.example",
                                    "email_verified": True,
                                    "nonce": o_ok["nonce"],
                                    "exp": now + 600,
                                }
                            )
                        }
                    ),
                )
                self.assertEqual(u_okta["id"], alice["id"])
                self.assertEqual(sessions.get_session_user(self.conn, tok_okta)["auth_method"], "oidc")

                # All 3 identities live cleanly on Alice's single account
                linked = [
                    r["provider"]
                    for r in self.conn.execute(
                        "SELECT provider FROM user_identities WHERE user_id = ? ORDER BY provider",
                        (alice["id"],),
                    ).fetchall()
                ]
                self.assertEqual(linked, ["entra", "google", "oidc"])

                # Generic OIDC rejects non-HTTPS endpoints cleanly
                with mock.patch.dict(
                    os.environ, {"WC_GENERIC_OIDC_TOKEN_URL": "http://insecure.okta.example/token"}
                ):
                    self.assertFalse(oidc.is_provider_configured("oidc"))
        finally:
            oidc._CLOCK = orig_clock

    def test_session_idle_and_absolute_timeouts(self) -> None:
        u = org.create_user(self.conn, "Session User")
        fake_now = [1_750_000_000.0]
        orig_clock = sessions._CLOCK
        sessions._CLOCK = lambda: fake_now[0]
        try:
            with mock.patch.dict(os.environ, {"WC_SESSION_IDLE_MINUTES": "10", "WC_SESSION_ABSOLUTE_HOURS": "1"}):
                tok = sessions.create_session(self.conn, u["id"], auth_method="local")
                # At +5 min: active & refreshes idle window to +15 min
                fake_now[0] += 300.0
                self.assertIsNotNone(sessions.get_session_user(self.conn, tok))
                # At +14 min (9 min after last seen): still alive!
                fake_now[0] += 540.0
                self.assertIsNotNone(sessions.get_session_user(self.conn, tok))
                # Idle > 10 min without activity -> expired!
                fake_now[0] += 601.0
                self.assertIsNone(sessions.get_session_user(self.conn, tok))

                # Absolute timeout caps sliding idle extensions at 1 hour
                tok2 = sessions.create_session(self.conn, u["id"], auth_method="local")
                for _ in range(11):
                    fake_now[0] += 300.0
                    self.assertIsNotNone(sessions.get_session_user(self.conn, tok2))
                fake_now[0] += 305.0  # > 60 min total
                self.assertIsNone(sessions.get_session_user(self.conn, tok2))
        finally:
            sessions._CLOCK = orig_clock

    def test_org_cycle_prevention_non_unique_names_csv_import_and_purge(self) -> None:
        admin = org.create_user(self.conn, "Org Admin", is_super_admin=True)
        # Non-unique display names permitted!
        chris1 = org.create_user(self.conn, "Chris Lee", email="chris1@corp.example", manager_id=admin["id"])
        chris2 = org.create_user(self.conn, "Chris Lee", email="chris2@corp.example", manager_id=chris1["id"])
        self.assertEqual(chris1["display_name"], chris2["display_name"])

        # Cycle prevention: cannot make admin report to chris2 (or chris1 report to chris2)
        with self.assertRaises(ConflictError):
            org.update_user(self.conn, admin["id"], manager_id=chris2["id"])
        with self.assertRaises(ConflictError):
            org.update_user(self.conn, chris1["id"], manager_id=chris1["id"])

        # CSV import creates/updates users and wires manager_email links
        csv_data = (
            "display_name,email,job_title,manager_email,is_super_admin,can_author_curricula\n"
            "VP Product,vp@corp.example,VP,chris1@corp.example,0,1\n"
            "PM One,pm1@corp.example,PM,vp@corp.example,0,0\n"
        )
        imp = org.import_users_csv(self.conn, csv_data, actor_id=admin["id"])
        self.assertEqual(imp["created"], 2)
        self.assertEqual(imp["errors"], [])
        vp_row = self.conn.execute("SELECT id, manager_id, can_author_curricula FROM users WHERE email='vp@corp.example'").fetchone()
        pm_row = self.conn.execute("SELECT id, manager_id FROM users WHERE email='pm1@corp.example'").fetchone()
        self.assertEqual(vp_row["manager_id"], chris1["id"])
        self.assertEqual(vp_row["can_author_curricula"], 1)
        self.assertEqual(pm_row["manager_id"], vp_row["id"])

        # Post-archival purge test:
        # 1. Two opted-in peer mentors (outside PM One's line chain) both hold L4 on d1.s1 and peer-endorse PM One at 3.0!
        peer1 = org.create_user(self.conn, "Peer One", mentor_listing_opt_in=True)
        peer2 = org.create_user(self.conn, "Peer Two", mentor_listing_opt_in=True)
        cat = _simple_catalog()
        ledger.grant_endorsement(self.conn, peer1["id"], "d1.s1", 4.0, admin["id"], cat)
        ledger.grant_endorsement(self.conn, peer2["id"], "d1.s1", 4.0, admin["id"], cat)
        req1 = ledger.create_signoff_request(self.conn, pm_row["id"], "d1.s1", 3.0, peer1["id"], cat)
        ledger.resolve_signoff_request(self.conn, req1["id"], peer1["id"], "approve", cat)
        req2 = ledger.create_signoff_request(self.conn, pm_row["id"], "d1.s1", 3.0, peer2["id"], cat)
        ledger.resolve_signoff_request(self.conn, req2["id"], peer2["id"], "approve", cat)

        # Cannot purge active user
        with self.assertRaises(ConflictError):
            org.purge_archived_user(self.conn, peer2["id"], actor_id=admin["id"])

        # Archive & purge both peer1 and peer2 -> BOTH endorsements on PM One stay distinct & PM keeps 3.0!
        org.archive_user(self.conn, peer1["id"], acting_admin_id=admin["id"])
        org.purge_archived_user(self.conn, peer1["id"], actor_id=admin["id"])
        org.archive_user(self.conn, peer2["id"], acting_admin_id=admin["id"])
        org.purge_archived_user(self.conn, peer2["id"], actor_id=admin["id"])

        self.assertIsNone(self.conn.execute("SELECT 1 FROM users WHERE id = ?", (peer1["id"],)).fetchone())
        self.assertIsNone(self.conn.execute("SELECT 1 FROM users WHERE id = ?", (peer2["id"],)).fetchone())

        pm_standing = ledger.get_learner_standings(self.conn, pm_row["id"])["d1.s1"]
        self.assertEqual(pm_standing["achieved_level"], 3.0)
        self.assertEqual(len(pm_standing["endorsements"]), 2)
        self.assertEqual(
            [e["approver_name"] for e in pm_standing["endorsements"]],
            ["Former member", "Former member"],
        )

        # Security event logged for purge
        events = audit_log.list_security_events(self.conn)
        self.assertTrue(any(e["event"] == "user_purged" and e["subject_id"] == peer1["id"] for e in events))

    def test_csv_preserves_omitted_flags_and_revokes_on_privilege_or_manager_change(self) -> None:
        admin = org.create_user(
            self.conn,
            "Root Admin",
            email="root@corp.example",
            is_super_admin=True,
            can_author_curricula=True,
            username="rootadmin",
            password="root admin passphrase",
        )
        author = org.create_user(
            self.conn,
            "Curator",
            email="curator@corp.example",
            can_author_curricula=True,
            username="curator",
            password="curator passphrase",
        )
        admin_tok = sessions.create_session(self.conn, admin["id"], auth_method="local")
        author_tok = sessions.create_session(self.conn, author["id"], auth_method="local")

        # CSV omits is_super_admin and can_author_curricula -> must NOT demote existing flags!
        csv_partial = (
            "display_name,email,job_title\n"
            "Root Admin Updated,root@corp.example,Chief Architect\n"
            "Curator Updated,curator@corp.example,Lead Author\n"
        )
        res1 = org.import_users_csv(self.conn, csv_partial, actor_id=admin["id"])
        self.assertEqual(res1["updated"], 2)
        self.assertEqual(res1["errors"], [])
        self.assertTrue(org.get_user_by_id(self.conn, admin["id"])["is_super_admin"])
        self.assertTrue(org.get_user_by_id(self.conn, curator_id := author["id"])["can_author_curricula"])
        self.assertIsNotNone(sessions.get_session_user(self.conn, admin_tok))
        self.assertIsNotNone(sessions.get_session_user(self.conn, author_tok))

        # Explicit CSV demotion of sole Super Admin is refused with row error!
        csv_demote_last = (
            "display_name,email,is_super_admin\n"
            "Root Admin Updated,root@corp.example,0\n"
        )
        res2 = org.import_users_csv(self.conn, csv_demote_last, actor_id=admin["id"])
        self.assertEqual(res2["skipped"], 1)
        self.assertTrue(len(res2["errors"]) == 1)
        self.assertTrue(org.get_user_by_id(self.conn, admin["id"])["is_super_admin"])

        # Explicit privilege drop or manager change revokes active sessions
        csv_drop_author = (
            "display_name,email,can_author_curricula,manager_email\n"
            "Curator Updated,curator@corp.example,0,root@corp.example\n"
        )
        res3 = org.import_users_csv(self.conn, csv_drop_author, actor_id=admin["id"])
        self.assertEqual(res3["updated"], 1)
        self.assertFalse(org.get_user_by_id(self.conn, curator_id)["can_author_curricula"])
        self.assertEqual(org.get_user_by_id(self.conn, curator_id)["manager_id"], admin["id"])
        self.assertIsNone(sessions.get_session_user(self.conn, author_tok))

    def test_local_auth_policy_no_username_oracle_and_concurrent_mfa_replay(self) -> None:
        local.bootstrap_super_admin(
            self.conn,
            local.ensure_setup_token(self.conn, print_banner=False),
            "Admin",
            "admin",
            "admin strong passphrase",
        )
        member = org.create_user(
            self.conn, "Member", username="member", password="member strong passphrase"
        )

        # P2 #5: When WC_LOCAL_AUTH=disabled, wrong password for member vs unknown username both return 401!
        with mock.patch.dict(os.environ, {"WC_LOCAL_AUTH": "disabled"}):
            with self.assertRaises(AuthError) as e_mem:
                local.login_with_password(self.conn, "member", "wrong password 123")
            with self.assertRaises(AuthError) as e_unk:
                local.login_with_password(self.conn, "doesnotexist", "wrong password 123")
            self.assertEqual(str(e_mem.exception), str(e_unk.exception))

            # Only exact right password triggers policy 403 for non-Super-Admin
            with self.assertRaises(ForbiddenError):
                local.login_with_password(self.conn, "member", "member strong passphrase")
            # Break-glass Super Admin still logs in
            ok = local.login_with_password(self.conn, "admin", "admin strong passphrase")
            self.assertEqual(ok["user"]["display_name"], "Admin")

        # P2 #6: Concurrent TOTP step & recovery code races across two mfa_tokens allow at most ONE success!
        fake_now = [1_750_000_020.0]
        orig_clock = local._TOTP_CLOCK
        local._TOTP_CLOCK = lambda: fake_now[0]
        try:
            setup = local.begin_totp_setup(self.conn, member["id"])
            step = int(fake_now[0] // 30)
            totp_code = local.compute_totp_code(setup["secret"], step)
            rec_codes = local.enable_totp(self.conn, member["id"], setup["secret"], totp_code)

            # Move to next step and issue 4 mfa_tokens for concurrent TOTP replay test
            fake_now[0] += 30.0
            next_code = local.compute_totp_code(setup["secret"], step + 1)
            tokens = [sessions.create_mfa_challenge(self.conn, member["id"]) for _ in range(4)]

            results = []
            res_lock = threading.Lock()
            barrier = threading.Barrier(4)

            def _try_totp(tok: str):
                barrier.wait()
                try:
                    local.verify_mfa_challenge(self.conn, tok, next_code)
                    with res_lock:
                        results.append("ok")
                except (AuthError, RateLimitError):
                    with res_lock:
                        results.append("rejected")

            threads = [threading.Thread(target=_try_totp, args=(t,)) for t in tokens]
            for th in threads:
                th.start()
            for th in threads:
                th.join()
            self.assertEqual(results.count("ok"), 1)
            self.assertEqual(results.count("rejected"), 3)

            # Concurrent recovery code race across 4 mfa_tokens -> at most ONE success!
            throttle.reset_auth_throttle(self.conn)
            rec_tokens = [sessions.create_mfa_challenge(self.conn, member["id"]) for _ in range(4)]
            rec_results = []
            barrier2 = threading.Barrier(4)

            def _try_rec(tok: str):
                barrier2.wait()
                try:
                    local.verify_mfa_challenge(self.conn, tok, rec_codes[0])
                    with res_lock:
                        rec_results.append("ok")
                except (AuthError, RateLimitError):
                    with res_lock:
                        rec_results.append("rejected")

            threads2 = [threading.Thread(target=_try_rec, args=(t,)) for t in rec_tokens]
            for th in threads2:
                th.start()
            for th in threads2:
                th.join()
            self.assertEqual(rec_results.count("ok"), 1)
            self.assertEqual(rec_results.count("rejected"), 3)
        finally:
            local._TOTP_CLOCK = orig_clock

    def test_holistic_security_regressions_oidc_totp_throttle_must_change_and_purge(self) -> None:
        import server

        admin = org.create_user(
            self.conn,
            "Root Admin",
            email="root@corp.example",
            is_super_admin=True,
            username="rootadmin",
            password="root admin strong passphrase",
        )
        alice = org.create_user(
            self.conn,
            "Alice Temp",
            email="alice@corp.example",
            username="alice",
            password="alice initial strong passphrase",
            must_change=True,
        )
        bob = org.create_user(
            self.conn,
            "Bob Member",
            email="bob@corp.example",
            username="bob",
            password="bob initial strong passphrase",
        )

        # 1. must_change_password enforced by login, session, and server._enforce_policy
        login_res = local.login_with_password(self.conn, "alice", "alice initial strong passphrase")
        self.assertTrue(login_res["must_change_password"])
        alice_user = sessions.get_session_user(self.conn, login_res["session_token"])
        self.assertTrue(alice_user["must_change_password"])
        fake_handler = object.__new__(server.WorkCurriculumHandler)
        fake_handler._require_auth = lambda: alice_user
        state_route, _ = server.resolve_route("GET", "/api/state")
        pw_route, _ = server.resolve_route("PUT", "/api/me/password")
        with self.assertRaises(ForbiddenError):
            fake_handler._enforce_policy(state_route)
        # /api/me/password is allowed while must_change_password is true
        self.assertEqual(fake_handler._enforce_policy(pw_route)["id"], alice["id"])
        local.change_own_password(
            self.conn,
            alice["id"],
            "alice initial strong passphrase",
            "alice rotated strong passphrase",
            keep_session_token=login_res["session_token"],
        )
        self.assertFalse(sessions.get_session_user(self.conn, login_res["session_token"])["must_change_password"])

        # 2. TOTP hardening: server-bound pending secret, min 16-byte secret, 409 on overwrite, Super Admin disable block even with SSO
        fake_now = [1_750_100_020.0]
        orig_clock = local._TOTP_CLOCK
        local._TOTP_CLOCK = lambda: fake_now[0]
        try:
            setup = local.begin_totp_setup(self.conn, admin["id"])
            step = int(fake_now[0] // 30)
            # Weak secret rejected
            with self.assertRaises(ValidationError):
                local.enable_totp(self.conn, admin["id"], "JBSWY3DP", "000000")
            # Mismatched secret (not matching totp_pending_secret) rejected
            other_secret = local.generate_totp_secret()
            with self.assertRaises(ValidationError):
                local.enable_totp(self.conn, admin["id"], other_secret, local.compute_totp_code(other_secret, step))
            # Valid enrollment succeeds
            local.enable_totp(self.conn, admin["id"], setup["secret"], local.compute_totp_code(setup["secret"], step))
            # Re-starting or overwriting TOTP while enabled fails with 409 Conflict
            with self.assertRaises(ConflictError):
                local.begin_totp_setup(self.conn, admin["id"])
            with self.assertRaises(ConflictError):
                local.enable_totp(self.conn, admin["id"], setup["secret"], local.compute_totp_code(setup["secret"], step))
            # Linking SSO does NOT allow Super Admin with local_credentials to disable TOTP when WC_ADMIN_MFA_REQUIRED=1
            with self.conn:
                self.conn.execute(
                    "INSERT INTO user_identities (provider, subject, user_id, created_at) VALUES ('entra', 'tid:oid-admin', ?, '2026-01-01T00:00:00Z')",
                    (admin["id"],),
                )
            fake_now[0] += 30.0
            with self.assertRaises(ForbiddenError):
                local.disable_totp(
                    self.conn,
                    admin["id"],
                    "root admin strong passphrase",
                    local.compute_totp_code(setup["secret"], step + 1),
                )
        finally:
            local._TOTP_CLOCK = orig_clock

        # 3. OIDC Login CSRF browser-binding cookie, NaN exp, and azp mismatch
        import urllib.parse
        oidc_env = {
            "WC_PUBLIC_ORIGIN": "https://wc.corp.example",
            "WC_OIDC_TENANT_ID": "tenant-1",
            "WC_OIDC_CLIENT_ID": "client-1",
            "WC_OIDC_CLIENT_SECRET": "secret-1",
        }
        with mock.patch.dict(os.environ, oidc_env, clear=False):
            cb_uri = "https://wc.corp.example/api/auth/oidc/entra/callback"
            auth_url = oidc.start_oidc_login(self.conn, cb_uri, provider="entra", browser_binding="cookie-tok-1")
            state1 = urllib.parse.parse_qs(urllib.parse.urlparse(auth_url).query)["state"][0]
            # Wrong browser binding cookie rejected before token exchange
            with self.assertRaises(AuthError):
                oidc.complete_oidc_callback(
                    self.conn,
                    "code123",
                    state1,
                    cb_uri,
                    token_fetcher=lambda *_: {"id_token": ""},
                    provider="entra",
                    browser_binding="wrong-cookie-token",
                )
            # NaN exp & azp mismatch rejected
            for bad_claims in (
                {"iss": "https://login.microsoftonline.com/tenant-1/v2.0", "aud": "client-1", "tid": "tenant-1", "oid": "u1", "nonce": "n", "exp": float("nan"), "email": "bob@corp.example"},
                {"iss": "https://login.microsoftonline.com/tenant-1/v2.0", "aud": ["client-1", "other"], "azp": "wrong-client", "tid": "tenant-1", "oid": "u1", "nonce": "n", "exp": time.time() + 600, "email": "bob@corp.example"},
            ):
                u_i = oidc.start_oidc_login(self.conn, cb_uri, provider="entra", browser_binding="cookie-tok-2")
                st_val = urllib.parse.parse_qs(urllib.parse.urlparse(u_i).query)["state"][0]
                nonce_row = self.conn.execute("SELECT nonce FROM oidc_auth_states WHERE state = ?", (st_val,)).fetchone()
                claims = dict(bad_claims, nonce=nonce_row["nonce"])
                tok = _fake_jwt(claims)
                with self.assertRaises(AuthError):
                    oidc.complete_oidc_callback(
                        self.conn,
                        "code123",
                        st_val,
                        cb_uri,
                        token_fetcher=lambda *_, t=tok: {"id_token": t},
                        provider="entra",
                        browser_binding="cookie-tok-2",
                    )

        # 4. Horizontal IP throttle preserved on valid login; multi-header X-Forwarded-For takes rightmost
        ip_key = "ip:203.0.113.9"
        for _ in range(3):
            throttle.pre_verify_throttle(self.conn, [ip_key])
        local.login_with_password(self.conn, "bob", "bob initial strong passphrase", client_ip="203.0.113.9")
        ip_row = self.conn.execute("SELECT failures FROM auth_throttle WHERE key = ?", (ip_key,)).fetchone()
        self.assertEqual(ip_row["failures"], 3)
        with mock.patch.dict(os.environ, {"TRUST_PROXY": "1"}):
            self.assertEqual(
                throttle.extract_client_ip(
                    {"X-Forwarded-For": "198.51.100.1", "x-forwarded-for": "203.0.113.50, 203.0.113.99"},
                    "10.0.0.1",
                ),
                "203.0.113.99",
            )

        # 5. update_user duplicate email -> 409 & mfa_challenges revoked on manager change
        with self.assertRaises(ConflictError):
            org.update_user(self.conn, bob["id"], email="ALICE@corp.example", actor_id=admin["id"])
        mfa_tok = sessions.create_mfa_challenge(self.conn, bob["id"])
        org.update_user(self.conn, bob["id"], manager_id=alice["id"], actor_id=admin["id"])
        self.assertFalse(sessions.consume_mfa_challenge(self.conn, mfa_tok))

        # 6. Single purged peer who endorsed twice CANNOT self-quorum into 3.0 + purge clears acct:mfa:* throttle
        solo_peer = org.create_user(self.conn, "Solo Peer", username="solopeer", password="solo peer strong passphrase", mentor_listing_opt_in=True)
        throttle.pre_verify_throttle(self.conn, ["acct:mfa:solopeer"])
        cat = _simple_catalog()
        ledger.grant_endorsement(self.conn, solo_peer["id"], "d1.s1", 4.0, admin["id"], cat)
        # Two endorsements from the SAME peer (e.g. 2.0 then 3.0)
        r1 = ledger.create_signoff_request(self.conn, bob["id"], "d1.s1", 2.0, solo_peer["id"], cat)
        ledger.resolve_signoff_request(self.conn, r1["id"], solo_peer["id"], "approve", cat)
        r2 = ledger.create_signoff_request(self.conn, bob["id"], "d1.s1", 3.0, solo_peer["id"], cat)
        ledger.resolve_signoff_request(self.conn, r2["id"], solo_peer["id"], "approve", cat)
        # Before purge: 1 distinct peer endorsed twice (2.0 & 3.0) -> still 1 peer, so achieved stays 0.0!
        before_st = ledger.get_learner_standings(self.conn, bob["id"])["d1.s1"]
        self.assertEqual(before_st["achieved_level"], 0.0)
        self.assertEqual(before_st["pending_peer_endorsement"]["target_level"], 3.0)
        # Archive & purge solo_peer -> MUST remain achieved 0.0 (NOT falsely promoted to 2.0/3.0!) and throttle cleared
        org.archive_user(self.conn, solo_peer["id"], acting_admin_id=admin["id"])
        org.purge_archived_user(self.conn, solo_peer["id"], actor_id=admin["id"])
        after_st = ledger.get_learner_standings(self.conn, bob["id"])["d1.s1"]
        self.assertEqual(after_st["achieved_level"], 0.0)
        self.assertEqual(after_st["pending_peer_endorsement"]["target_level"], 3.0)
        self.assertIsNone(self.conn.execute("SELECT 1 FROM auth_throttle WHERE key = 'acct:mfa:solopeer'").fetchone())


if __name__ == "__main__":
    unittest.main()
