"""Tests for ordered schema migrations (v0/v1/v2/v3 -> v4), DB path resolution, structured logging, and router table."""

from __future__ import annotations

import json
import os
import sqlite3
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

import server
from lc_engine import auth, db, logging_setup, migrations


class TestMigrationsAndDbPath(unittest.TestCase):
    def setUp(self) -> None:
        self.tmpdir = tempfile.TemporaryDirectory()
        self.tmp = Path(self.tmpdir.name)

    def tearDown(self) -> None:
        self.tmpdir.cleanup()

    def test_fresh_init_sets_latest_version_with_no_snapshot_and_is_idempotent(self) -> None:
        db_path = self.tmp / "fresh.db"
        conn = db.init_db(db_path=db_path)
        try:
            self.assertEqual(migrations.get_user_version(conn), migrations.LATEST_VERSION)
            baks = list(self.tmp.glob("*.bak"))
            self.assertEqual(baks, [])
            user_cols = {r[1] for r in conn.execute("PRAGMA table_info(users)").fetchall()}
            self.assertIn("display_name", user_cols)
            self.assertIn("manager_id", user_cols)
            self.assertIn("is_super_admin", user_cols)
            self.assertIn("can_author_curricula", user_cols)
            self.assertIn("mentor_listing_opt_in", user_cols)
            end_cols = {r[1] for r in conn.execute("PRAGMA table_info(endorsements)").fetchall()}
            self.assertIn("skill_hash", end_cols)
            for tbl in ("db_packs", "db_pack_entities", "curriculum_assignments"):
                self.assertIsNotNone(
                    conn.execute(
                        "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (tbl,)
                    ).fetchone(),
                    f"Missing table {tbl}",
                )
            self.assertIsNone(
                conn.execute(
                    "SELECT 1 FROM sqlite_master WHERE type='table' AND name='pin_rate_limits'"
                ).fetchone()
            )
        finally:
            conn.close()

        # Re-opening an already-migrated DB creates no snapshot and runs no migrations.
        conn2 = db.get_connection(db_path)
        try:
            res = migrations.run_migrations(conn2, db_path=db_path)
            self.assertEqual(res["applied"], [])
            self.assertIsNone(res["snapshot"])
            self.assertEqual(migrations.get_user_version(conn2), migrations.LATEST_VERSION)
        finally:
            conn2.close()

    def test_legacy_v0_db_upgrades_to_v3_preserving_endorsements_and_migrating_roles(self) -> None:
        db_path = self.tmp / "legacy.db"
        raw = sqlite3.connect(str(db_path))
        try:
            # Build an authentic pre-migration v0 database with users, sessions, endorsements, rollbacks, placements.
            raw.executescript(
                """
                PRAGMA user_version = 0;
                CREATE TABLE users (
                  id INTEGER PRIMARY KEY AUTOINCREMENT,
                  name TEXT NOT NULL UNIQUE COLLATE NOCASE,
                  role TEXT NOT NULL CHECK(role IN ('admin', 'learner')),
                  pin_hash TEXT NOT NULL,
                  pin_salt TEXT NOT NULL,
                  theme_id TEXT DEFAULT 'atlas',
                  theme_mode TEXT DEFAULT 'dark',
                  accent_color TEXT DEFAULT '#1F8A88',
                  created_at TEXT NOT NULL
                );
                CREATE TABLE sessions (
                  token_hash TEXT PRIMARY KEY,
                  user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                  created_at TEXT NOT NULL,
                  expires_at TEXT NOT NULL
                );
                CREATE TABLE revocation_batches (
                  id INTEGER PRIMARY KEY AUTOINCREMENT,
                  mode TEXT NOT NULL,
                  target_approver_a INTEGER NOT NULL,
                  target_approver_b INTEGER,
                  skill_id TEXT,
                  since_ts TEXT,
                  until_ts TEXT,
                  reason TEXT NOT NULL DEFAULT '',
                  created_by_admin_id INTEGER NOT NULL,
                  created_at TEXT NOT NULL,
                  undone_at TEXT,
                  undone_by_admin_id INTEGER
                );
                CREATE TABLE endorsements (
                  id INTEGER PRIMARY KEY AUTOINCREMENT,
                  learner_id INTEGER NOT NULL,
                  skill_id TEXT NOT NULL,
                  level_x2 INTEGER NOT NULL,
                  approver_id INTEGER NOT NULL,
                  approver_was_admin INTEGER NOT NULL,
                  created_at TEXT NOT NULL,
                  revoked_by_batch_id INTEGER
                );
                CREATE TABLE active_skills (
                  user_id INTEGER NOT NULL,
                  skill_id TEXT NOT NULL,
                  pinned_at TEXT NOT NULL,
                  PRIMARY KEY (user_id, skill_id)
                );
                CREATE TABLE placement_submissions (
                  id INTEGER PRIMARY KEY AUTOINCREMENT,
                  learner_id INTEGER NOT NULL,
                  domain_id TEXT NOT NULL,
                  proposals_json TEXT NOT NULL,
                  status TEXT NOT NULL CHECK(status IN ('pending', 'reviewed')),
                  created_at TEXT NOT NULL,
                  reviewed_by_admin_id INTEGER,
                  reviewed_at TEXT
                );
                INSERT INTO users (id, name, role, pin_hash, pin_salt, created_at)
                VALUES (1, 'Dana', 'admin', 'h', 's', '2025-01-01T00:00:00Z'),
                       (2, 'Sam', 'learner', 'h', 's', '2025-01-01T00:00:00Z'),
                       (3, 'Lee', 'learner', 'h', 's', '2025-01-01T00:00:00Z');
                INSERT INTO sessions (token_hash, user_id, created_at, expires_at)
                VALUES ('old-pin-session', 1, '2025-01-01T00:00:00Z', '2030-01-01T00:00:00Z');
                INSERT INTO endorsements (id, learner_id, skill_id, level_x2, approver_id, approver_was_admin, created_at)
                VALUES (100, 2, 'd1.a', 6, 1, 1, '2025-01-02T00:00:00Z'),
                       (101, 2, 'd1.b', 6, 3, 0, '2025-01-02T00:00:00Z');
                INSERT INTO placement_submissions (id, learner_id, domain_id, proposals_json, status, created_at)
                VALUES (10, 2, 'd1', '[]', 'pending', '2025-01-02T00:00:00Z'),
                       (11, 2, 'd1', '[{"skill_id":"d1.a","proposed_level":2.0}]', 'pending', '2025-01-03T00:00:00Z');
                """
            )
            raw.commit()
        finally:
            raw.close()

        # First upgrade: automatic pre-migration .bak snapshot created, v1 + v2 + v3 + v4 run.
        conn = db.init_db(db_path=db_path)
        try:
            self.assertEqual(migrations.get_user_version(conn), migrations.LATEST_VERSION)
            baks = list(self.tmp.glob(f"legacy.db.pre-v{migrations.LATEST_VERSION}-*.bak"))
            self.assertEqual(len(baks), 1)
            self.assertGreater(baks[0].stat().st_size, 0)

            # Snapshot preserves pre-migration state
            snap_conn = sqlite3.connect(str(baks[0]))
            try:
                self.assertEqual(migrations.get_user_version(snap_conn), 0)
                self.assertEqual(
                    snap_conn.execute("SELECT COUNT(*) FROM placement_submissions").fetchone()[0], 2
                )
            finally:
                snap_conn.close()

            # Verify v3 users table rebuild + role -> is_super_admin migration
            cols = {r[1] for r in conn.execute("PRAGMA table_info(users)").fetchall()}
            self.assertIn("display_name", cols)
            self.assertIn("manager_id", cols)
            self.assertIn("is_super_admin", cols)
            self.assertIn("can_author_curricula", cols)
            self.assertIn("mentor_listing_opt_in", cols)
            self.assertNotIn("pin_hash", cols)
            self.assertNotIn("role", cols)

            u1 = conn.execute("SELECT display_name, is_super_admin FROM users WHERE id = 1").fetchone()
            u2 = conn.execute("SELECT display_name, is_super_admin FROM users WHERE id = 2").fetchone()
            self.assertEqual((u1[0], u1[1]), ("Dana", 1))
            self.assertEqual((u2[0], u2[1]), ("Sam", 0))

            # Non-unique display_name allowed in v3!
            conn.execute(
                "INSERT INTO users (display_name, created_at, updated_at) VALUES ('Sam', '2026-01-01T00:00:00Z', '2026-01-01T00:00:00Z')"
            )
            conn.commit()

            # Legacy PIN sessions dropped and pin_rate_limits dropped
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM sessions").fetchone()[0], 0)
            self.assertIsNone(
                conn.execute(
                    "SELECT 1 FROM sqlite_master WHERE type='table' AND name='pin_rate_limits'"
                ).fetchone()
            )

            # New v3 + v4 tables created
            for tbl in (
                "user_identities",
                "local_credentials",
                "auth_throttle",
                "oidc_auth_states",
                "mfa_challenges",
                "visibility_grants",
                "signoff_requests",
                "security_events",
                "app_meta",
                "pack_settings",
                "user_tree_preferences",
                "db_packs",
                "db_pack_entities",
                "curriculum_assignments",
            ):
                self.assertIsNotNone(
                    conn.execute(
                        "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (tbl,)
                    ).fetchone(),
                    f"Missing table {tbl}",
                )
            end_cols = {r[1] for r in conn.execute("PRAGMA table_info(endorsements)").fetchall()}
            self.assertIn("skill_hash", end_cols)

            # Endorsements preserved and approver_was_admin back-filled to approver_authority
            e100 = conn.execute(
                "SELECT approver_authority FROM endorsements WHERE id = 100"
            ).fetchone()
            e101 = conn.execute(
                "SELECT approver_authority FROM endorsements WHERE id = 101"
            ).fetchone()
            self.assertEqual(e100[0], "guide")
            self.assertEqual(e101[0], "peer")

            # Duplicate pending placements deduped to MAX(id)
            pending_ids = [
                r[0]
                for r in conn.execute(
                    "SELECT id FROM placement_submissions WHERE status='pending'"
                ).fetchall()
            ]
            self.assertEqual(pending_ids, [11])

            # Seed retired XP keys and rewind user_version=1 to verify idempotent v2+v3 re-run
            conn.execute(
                "UPDATE users SET celebrations_json = ? WHERE id = 2",
                (
                    '{"initialized":true,"home_seen_level":7,"home_seen_rank_title":"Apprentice",'
                    '"last_celebration":{"seen_at":"2026-01-01T00:00:00Z"},'
                    '"home_seen_badge_keys":["skill:d1.a:solid"]}',
                ),
            )
            conn.execute("PRAGMA user_version = 1")
            conn.commit()
        finally:
            conn.close()

        conn2 = db.init_db(db_path=db_path)
        try:
            self.assertEqual(migrations.get_user_version(conn2), migrations.LATEST_VERSION)
            cel = json.loads(
                conn2.execute("SELECT celebrations_json FROM users WHERE id = 2").fetchone()[0]
            )
            self.assertNotIn("home_seen_level", cel)
            self.assertNotIn("home_seen_rank_title", cel)
            self.assertNotIn("last_celebration", cel)
            self.assertEqual(cel["home_seen_badge_keys"], ["skill:d1.a:solid"])
            self.assertEqual(conn2.execute("PRAGMA foreign_key_check").fetchall(), [])

            conn2.execute(
                "INSERT INTO placement_submissions (learner_id, domain_id, proposals_json, status, created_at) "
                "VALUES (2, 'd2', '[]', 'pending', '2026-01-04T00:00:00Z')"
            )
            conn2.commit()
        finally:
            conn2.close()

        bak_count_before = len(list(self.tmp.glob("legacy.db.pre-v*.bak")))
        conn3 = db.init_db(db_path=db_path)
        try:
            self.assertEqual(len(list(self.tmp.glob("legacy.db.pre-v*.bak"))), bak_count_before)
            self.assertEqual(
                conn3.execute("SELECT COUNT(*) FROM placement_submissions").fetchone()[0], 2
            )
        finally:
            conn3.close()

    def test_v3_db_upgrades_cleanly_to_v4_and_is_idempotent(self) -> None:
        db_path = self.tmp / "v3_only.db"
        conn = db.init_db(db_path=db_path)
        try:
            # Simulate a pre-M4 v3 database by removing v4 tables & skill_hash column.
            with conn:
                conn.execute("DROP TABLE curriculum_assignments")
                conn.execute("DROP TABLE db_pack_entities")
                conn.execute("DROP TABLE db_packs")
                conn.execute(
                    """
                    CREATE TABLE endorsements_v3 (
                      id INTEGER PRIMARY KEY AUTOINCREMENT,
                      learner_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                      skill_id TEXT NOT NULL,
                      level_x2 INTEGER NOT NULL CHECK(level_x2 BETWEEN 1 AND 8),
                      approver_id INTEGER REFERENCES users(id) ON DELETE SET NULL,
                      approver_authority TEXT NOT NULL CHECK(approver_authority IN ('guide', 'line', 'peer')),
                      created_at TEXT NOT NULL,
                      revoked_by_batch_id INTEGER REFERENCES revocation_batches(id)
                    )
                    """
                )
                conn.execute("DROP TABLE endorsements")
                conn.execute("ALTER TABLE endorsements_v3 RENAME TO endorsements")
                conn.execute("PRAGMA user_version = 3")
        finally:
            conn.close()

        upgraded = db.init_db(db_path=db_path)
        try:
            self.assertEqual(migrations.get_user_version(upgraded), migrations.LATEST_VERSION)
            end_cols = {r[1] for r in upgraded.execute("PRAGMA table_info(endorsements)").fetchall()}
            self.assertIn("skill_hash", end_cols)
            for tbl in ("db_packs", "db_pack_entities", "curriculum_assignments"):
                self.assertIsNotNone(
                    upgraded.execute(
                        "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (tbl,)
                    ).fetchone()
                )
            # Re-running _migration_v4 directly is idempotent
            migrations._migration_v4(upgraded)
            self.assertEqual(upgraded.execute("PRAGMA foreign_key_check").fetchall(), [])
        finally:
            upgraded.close()

    def test_v4_db_upgrades_cleanly_to_v5_and_supports_multi_provider_oidc(self) -> None:
        db_path = self.tmp / "v4_only.db"
        conn = db.init_db(db_path=db_path)
        try:
            with conn:
                conn.execute(
                    """
                    INSERT INTO users (id, display_name, email, job_title, created_at, updated_at)
                    VALUES (1, 'Alice', 'alice@corp.example', 'Eng', '2026-01-01T00:00:00Z', '2026-01-01T00:00:00Z')
                    """
                )
                # Simulate v4 user_identities (entra/local only) and v4 oidc_auth_states (no provider col)
                conn.execute("DROP TABLE user_identities")
                conn.execute(
                    """
                    CREATE TABLE user_identities (
                      provider TEXT NOT NULL CHECK(provider IN ('entra', 'local')),
                      subject TEXT NOT NULL,
                      user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                      created_at TEXT NOT NULL,
                      last_login_at TEXT,
                      PRIMARY KEY (provider, subject)
                    )
                    """
                )
                conn.execute(
                    """
                    INSERT INTO user_identities (provider, subject, user_id, created_at)
                    VALUES ('entra', 't1:oid1', 1, '2026-01-01T00:00:00Z')
                    """
                )
                conn.execute("DROP TABLE oidc_auth_states")
                conn.execute(
                    """
                    CREATE TABLE oidc_auth_states (
                      state TEXT PRIMARY KEY,
                      nonce TEXT NOT NULL,
                      code_verifier TEXT NOT NULL,
                      created_at REAL NOT NULL,
                      expires_at REAL NOT NULL
                    )
                    """
                )
                conn.execute("PRAGMA user_version = 4")
        finally:
            conn.close()

        upgraded = db.init_db(db_path=db_path)
        try:
            self.assertEqual(migrations.get_user_version(upgraded), migrations.LATEST_VERSION)
            cols = {r[1] for r in upgraded.execute("PRAGMA table_info(oidc_auth_states)").fetchall()}
            self.assertIn("provider", cols)
            # Existing entra identity preserved, AND google + oidc identities now accepted!
            with upgraded:
                upgraded.execute(
                    """
                    INSERT INTO user_identities (provider, subject, user_id, created_at)
                    VALUES ('google', 'gsub-1', 1, '2026-01-02T00:00:00Z'),
                           ('oidc', 'https://okta.example:osub-1', 1, '2026-01-02T00:00:00Z')
                    """
                )
            provs = [
                r[0]
                for r in upgraded.execute(
                    "SELECT provider FROM user_identities WHERE user_id = 1 ORDER BY provider"
                ).fetchall()
            ]
            self.assertEqual(provs, ["entra", "google", "oidc"])
            self.assertEqual(upgraded.execute("PRAGMA foreign_key_check").fetchall(), [])
        finally:
            upgraded.close()

    def test_db_path_precedence_and_legacy_fallback(self) -> None:
        with mock.patch.dict(os.environ, {"WC_DB_PATH": "/tmp/wc.db", "LC_DB_PATH": "/tmp/lc.db"}):
            self.assertEqual(db.get_db_path(), Path("/tmp/wc.db"))
        with mock.patch.dict(os.environ, {"LC_DB_PATH": "/tmp/lc.db"}, clear=True):
            self.assertEqual(db.get_db_path(), Path("/tmp/lc.db"))

        new_default = self.tmp / "workcurriculum.db"
        legacy_default = self.tmp / "lifecurriculum.db"
        with mock.patch.dict(os.environ, {}, clear=True):
            with mock.patch.object(db, "DEFAULT_DB_PATH", new_default), mock.patch.object(
                db, "LEGACY_DEFAULT_DB_PATH", legacy_default
            ):
                self.assertEqual(db.get_db_path(), new_default)
                legacy_default.write_bytes(b"")
                self.assertEqual(db.get_db_path(), legacy_default)
                new_default.write_bytes(b"")
                self.assertEqual(db.get_db_path(), new_default)


class TestLoggingAndRouteTable(unittest.TestCase):
    def test_access_and_exception_logging_redacts_query_strings_names_and_messages(self) -> None:
        rec = logging_setup.build_access_record(
            method="GET",
            route="/api/state?learner_id=42&secret=Alice",
            status=200,
            ms=12.34,
            user_id=7,
            req_id="abc123",
        )
        self.assertEqual(set(rec.keys()), set(logging_setup.ACCESS_FIELDS))
        self.assertEqual(rec["route"], "/api/state")
        serialized = json.dumps(rec)
        self.assertNotIn("learner_id", serialized)
        self.assertNotIn("Alice", serialized)

        try:
            raise RuntimeError("Sensitive display name Sam Jordan failed at level 3.5")
        except RuntimeError as exc:
            exc_rec = logging_setup.build_exception_record(
                exc, method="POST", route="/api/endorsements?token=secret", req_id="req99"
            )
        exc_json = json.dumps(exc_rec)
        self.assertEqual(exc_rec["exc_class"], "RuntimeError")
        self.assertEqual(exc_rec["route"], "/api/endorsements")
        self.assertNotIn("Sam Jordan", exc_json)
        self.assertNotIn("secret", exc_json)
        self.assertTrue(len(exc_rec["stack"]) >= 1)

    def test_route_table_matching_normalization_and_policy_metadata(self) -> None:
        route, params = server.resolve_route("PUT", "/api/admin/users/42")
        self.assertIsNotNone(route)
        self.assertEqual(route.template, "/api/admin/users/{user_id}")
        self.assertEqual(route.auth, server.AUTH_ADMIN)
        self.assertEqual(params, {"user_id": 42})

        c_route, _ = server.resolve_route("GET", "/api/admin/curriculum")
        self.assertIsNotNone(c_route)
        self.assertEqual(c_route.auth, server.AUTH_CURRICULUM)

        q_route, q_params = server.resolve_route("GET", "/api/domains/safety%2Dreadiness/quiz")
        self.assertIsNotNone(q_route)
        self.assertEqual(q_params, {"domain_id": "safety-readiness"})
        self.assertEqual(q_route.auth, server.AUTH_SESSION)
        self.assertEqual(q_route.policy.get("subject_from"), "query:learner_id")

        with self.assertRaises(auth.ValidationError):
            server.resolve_route("PUT", "/api/admin/users/not-an-int")

        unmatched, _ = server.resolve_route("GET", "/api/nonexistent")
        self.assertIsNone(unmatched)

    def test_bounded_concurrency_semaphore_rejects_with_503_when_full_and_releases(self) -> None:
        srv = object.__new__(server.WorkCurriculumServer)
        srv.max_concurrent_requests = 1
        srv.request_slot_wait_seconds = 0.01
        srv._request_slots = threading.BoundedSemaphore(1)
        srv.shutdown_request = mock.MagicMock()

        self.assertTrue(srv._request_slots.acquire(blocking=False))
        fake_req = mock.MagicMock()
        srv.process_request(fake_req, ("127.0.0.1", 12345))
        fake_req.sendall.assert_called_once()
        sent = fake_req.sendall.call_args[0][0]
        self.assertIn(b"503 Service Unavailable", sent)
        self.assertIn(b"Retry-After: 1", sent)
        srv.shutdown_request.assert_called_once_with(fake_req)

        srv._request_slots.release()
        self.assertTrue(srv._request_slots.acquire(blocking=False))
        with mock.patch.object(
            server.ThreadingHTTPServer, "process_request_thread", side_effect=RuntimeError("boom")
        ):
            with self.assertRaises(RuntimeError):
                srv.process_request_thread(fake_req, ("127.0.0.1", 12345))
        self.assertTrue(srv._request_slots.acquire(blocking=False))
        srv._request_slots.release()

    def test_v4_to_v6_preserves_foreign_keys_pragma_and_repairs_active_skills_fk(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            db_path = Path(td) / "v4_to_v6.db"
            conn = db.init_db(db_path=db_path)
            try:
                # Rewind schema to v4 (without v5/v6 columns & without FK on active_skills)
                conn.execute("PRAGMA foreign_keys = OFF")
                with conn:
                    conn.execute("DROP INDEX IF EXISTS idx_users_email_unique")
                    conn.execute("DROP TABLE active_skills")
                    conn.execute(
                        "CREATE TABLE active_skills (user_id INTEGER NOT NULL, skill_id TEXT NOT NULL, pinned_at TEXT NOT NULL, PRIMARY KEY (user_id, skill_id))"
                    )
                    conn.execute("PRAGMA user_version = 4")
                conn.execute("PRAGMA foreign_keys = ON")
            finally:
                conn.close()

            upgraded = db.init_db(db_path=db_path)
            try:
                self.assertEqual(migrations.get_user_version(upgraded), migrations.LATEST_VERSION)
                # Regression: PRAGMA foreign_keys MUST remain ON (1) after v5/v6 migrations!
                self.assertEqual(upgraded.execute("PRAGMA foreign_keys").fetchone()[0], 1)

                lc_cols = {r[1] for r in upgraded.execute("PRAGMA table_info(local_credentials)").fetchall()}
                oidc_cols = {r[1] for r in upgraded.execute("PRAGMA table_info(oidc_auth_states)").fetchall()}
                end_cols = {r[1] for r in upgraded.execute("PRAGMA table_info(endorsements)").fetchall()}
                self.assertIn("totp_pending_secret", lc_cols)
                self.assertIn("browser_binding_hash", oidc_cols)
                self.assertIn("purged_approver_token", end_cols)

                # active_skills now carries a real FK to users(id)
                fks = upgraded.execute("PRAGMA foreign_key_list(active_skills)").fetchall()
                self.assertTrue(any(row[2] == "users" for row in fks))

                # Partial unique index on email exists
                idx = upgraded.execute(
                    "SELECT 1 FROM sqlite_master WHERE type='index' AND name='idx_users_email_unique'"
                ).fetchone()
                self.assertIsNotNone(idx)
                self.assertEqual(upgraded.execute("PRAGMA foreign_key_check").fetchall(), [])
            finally:
                upgraded.close()


if __name__ == "__main__":
    unittest.main()
