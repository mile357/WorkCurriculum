"""Comprehensive tests for SQLCipher encryption at rest, separate-key backups, restore, and rekey."""

from __future__ import annotations

import hashlib
import io
import json
import os
import secrets
import sqlite3
import stat
import tempfile
import time
import unittest
import zipfile
from pathlib import Path
from unittest import mock

from lc_engine import backups, crypto, db, ledger, migrations, org, packs
from lc_engine.errors import ConflictError, ServiceUnavailableError
from scripts import backup_db, create_admin, rekey, restore_backup


@unittest.skipUnless(crypto.has_sqlcipher(), "sqlcipher3 is required for encryption tests")
class TestEncryptionAndBackups(unittest.TestCase):
    def setUp(self) -> None:
        self.tmpdir = tempfile.TemporaryDirectory()
        self.tmp = Path(self.tmpdir.name)
        self.data_dir = self.tmp / "data"
        self.secrets_dir = self.tmp / "secrets"
        self.backup_dir = self.tmp / "backups"
        self.packs_dir = self.tmp / "packs"
        self.data_dir.mkdir(parents=True)
        self.secrets_dir.mkdir(parents=True)
        self.backup_dir.mkdir(parents=True)
        self.packs_dir.mkdir(parents=True)

        self.key_a = self.secrets_dir / "key_a"
        self.key_b = self.secrets_dir / "key_b"
        self.key_c = self.secrets_dir / "key_c"
        self.key_d = self.secrets_dir / "key_d"
        crypto.generate_raw_key_file(self.key_a)
        crypto.generate_raw_key_file(self.key_b)
        crypto.generate_raw_key_file(self.key_c)
        crypto.generate_raw_key_file(self.key_d)

        # Isolate tests from any ambient encryption/backup env vars.
        self._env_patch = mock.patch.dict(
            os.environ,
            {
                "WC_REQUIRE_ENCRYPTION": "",
                "WC_DB_KEY_FILE": "",
                "WC_BACKUP_KEY_FILE": "",
                "WC_DB_KEY": "",
                "WC_BACKUP_KEY": "",
                "WC_BACKUP_DIR": "",
            },
            clear=False,
        )
        self._env_patch.start()

    def tearDown(self) -> None:
        self._env_patch.stop()
        self.tmpdir.cleanup()

    def _seed_encrypted_db(self, db_path: Path, key_file: Path) -> dict:
        conn = db.init_db(db_path=db_path, key_file=key_file, require_encryption=True)
        try:
            admin = org.create_user(
                conn,
                display_name="Org Admin",
                email="admin@example.com",
                is_super_admin=True,
                username="orgadmin",
                password="CorrectHorseBattery99!",
            )
            member = org.create_user(
                conn,
                display_name="Alex Engineer",
                email="alex@example.com",
                manager_id=admin["id"],
                username="alexeng",
                password="AnotherLongPassword88!",
            )
            catalog = packs.load_catalog(conn)
            first_skill_id = next(
                sid for sid, sdef in catalog["skills"].items() if not sdef.get("disabled")
            )
            ledger.grant_endorsement(
                conn,
                learner_id=member["id"],
                skill_id=first_skill_id,
                level=3.0,
                approver_id=admin["id"],
                catalog=catalog,
            )
            return {
                "admin_id": admin["id"],
                "member_id": member["id"],
                "skill_id": first_skill_id,
            }
        finally:
            conn.close()

    # ------------------------------------------------------------------
    # 1. Key file parsing, validation, and guardrails
    # ------------------------------------------------------------------

    def test_key_file_parsing_hex_raw_bytes_and_rejections(self) -> None:
        # 64-char hex with uppercase and whitespace
        hex_upper = secrets.token_hex(32).upper()
        kf_hex = self.secrets_dir / "hex_upper"
        kf_hex.write_text(f"  {hex_upper}\n\n", encoding="ascii")
        self.assertEqual(crypto.load_raw_key_hex(kf_hex), hex_upper.lower())

        # Exact 32 raw bytes
        raw32 = secrets.token_bytes(32)
        kf_raw = self.secrets_dir / "raw32"
        kf_raw.write_bytes(raw32)
        self.assertEqual(crypto.load_raw_key_hex(kf_raw), raw32.hex())

        # Empty file rejected
        kf_empty = self.secrets_dir / "empty"
        kf_empty.write_bytes(b"")
        with self.assertRaises(RuntimeError):
            crypto.load_raw_key_hex(kf_empty)

        # Short / malformed / non-hex rejected
        for name, content in [
            ("short", b"deadbeef\n"),
            ("non_hex", (b"z" * 64) + b"\n"),
            ("all_zero_hex", (b"0" * 64) + b"\n"),
            ("all_zero_raw", b"\x00" * 32),
            ("spaces_raw", b" " * 32),
            ("too_long", (b"a" * 66) + b"\n"),
        ]:
            bad = self.secrets_dir / name
            bad.write_bytes(content)
            with self.assertRaises(RuntimeError, msg=f"Should reject {name}"):
                crypto.load_raw_key_hex(bad)

        # Missing path and directory rejected
        with self.assertRaises(RuntimeError):
            crypto.load_raw_key_hex(self.secrets_dir / "does-not-exist")
        with self.assertRaises(RuntimeError):
            crypto.load_raw_key_hex(self.secrets_dir)

        # Env var WC_DB_KEY and WC_BACKUP_KEY strictly refused
        with mock.patch.dict(os.environ, {"WC_DB_KEY": secrets.token_hex(32)}):
            with self.assertRaises(RuntimeError) as ctx:
                crypto.resolve_db_key_file()
            self.assertIn("WC_DB_KEY", str(ctx.exception))

        with mock.patch.dict(os.environ, {"WC_BACKUP_KEY": secrets.token_hex(32)}):
            with self.assertRaises(RuntimeError) as ctx:
                crypto.load_raw_key_hex(self.key_a)
            self.assertIn("WC_BACKUP_KEY", str(ctx.exception))

        # Key file inside DB data dir (sibling or nested subdir) refused
        db_file = self.data_dir / "workcurriculum.db"
        key_in_data = self.data_dir / "wc_db_key"
        crypto.generate_raw_key_file(key_in_data)
        with self.assertRaises(RuntimeError) as ctx:
            crypto.load_raw_key_hex(key_in_data, db_path=db_file)
        self.assertIn("database data directory", str(ctx.exception))

        nested_key = self.data_dir / "nested" / "wc_db_key"
        crypto.generate_raw_key_file(nested_key)
        with self.assertRaises(RuntimeError):
            crypto.load_raw_key_hex(nested_key, db_path=db_file)

        # Distinct key check
        hex_a = crypto.load_raw_key_hex(self.key_a)
        hex_b = crypto.load_raw_key_hex(self.key_b)
        crypto.ensure_keys_distinct(hex_a, hex_b)
        with self.assertRaises(RuntimeError):
            crypto.ensure_keys_distinct(hex_a, hex_a)

    # ------------------------------------------------------------------
    # 2. SQLCipher enforcement, temp_store=MEMORY, CRUD & IntegrityError
    # ------------------------------------------------------------------

    def test_require_encryption_enforces_sqlcipher_and_handles_crud_errors(self) -> None:
        db_path = self.data_dir / "encrypted.db"

        # WC_REQUIRE_ENCRYPTION=1 without key file fails closed
        with mock.patch.dict(
            os.environ,
            {
                "WC_REQUIRE_ENCRYPTION": "1",
                "WC_DB_KEY_FILE": str(self.secrets_dir / "missing_key"),
            },
        ):
            with self.assertRaises(RuntimeError):
                db.get_connection(db_path)

        # Open with valid key under WC_REQUIRE_ENCRYPTION=1
        with mock.patch.dict(
            os.environ,
            {
                "WC_REQUIRE_ENCRYPTION": "1",
                "WC_DB_KEY_FILE": str(self.key_a),
            },
        ):
            conn = db.init_db(db_path=db_path)
            try:
                self.assertTrue(db.is_connection_encrypted(conn))
                # PRAGMA temp_store == 2 (MEMORY)
                ts = conn.execute("PRAGMA temp_store").fetchone()[0]
                self.assertEqual(int(ts), 2)
                self.assertEqual(migrations.get_user_version(conn), migrations.LATEST_VERSION)

                # Create user + verify duplicate username triggers ConflictError under sqlcipher3
                u1 = org.create_user(
                    conn,
                    display_name="First Admin",
                    email="first@example.com",
                    is_super_admin=True,
                    username="dupuser",
                    password="SuperLongPassword123!",
                )
                self.assertEqual(u1["display_name"], "First Admin")
                with self.assertRaises(ConflictError):
                    org.create_user(
                        conn,
                        display_name="Second User",
                        email="second@example.com",
                        username="dupuser",
                        password="AnotherLongPassword123!",
                    )
            finally:
                conn.close()

        # Verify on-disk file is NOT plaintext SQLite
        self.assertTrue(db_path.is_file())
        self.assertFalse(crypto.is_plaintext_sqlite_file(db_path))
        self.assertNotEqual(db_path.read_bytes()[:16], crypto.SQLITE_PLAINTEXT_HEADER)

        # Wrong key is rejected cleanly
        with self.assertRaises(RuntimeError) as ctx:
            db.get_connection(db_path, key_file=self.key_b, require_encryption=True)
        self.assertIn("wrong key", str(ctx.exception).lower())

        # Plaintext DB is rejected when encryption is enabled
        plain_db = self.data_dir / "plain.db"
        pconn = db.init_db(db_path=plain_db, require_encryption=False)
        self.assertFalse(db.is_connection_encrypted(pconn))
        pconn.close()
        self.assertTrue(crypto.is_plaintext_sqlite_file(plain_db))

        with self.assertRaises(RuntimeError) as ctx:
            db.get_connection(plain_db, key_file=self.key_a, require_encryption=True)
        self.assertIn("encrypt-plaintext", str(ctx.exception))

        # scripts/create_admin.py works cleanly with --key-file on encrypted DB
        rc = create_admin.main(
            [
                "--username",
                "cliadmin",
                "--display-name",
                "CLI Admin",
                "--password",
                "BreakGlassPassword2026!",
                "--db",
                str(db_path),
                "--key-file",
                str(self.key_a),
            ]
        )
        self.assertEqual(rc, 0)
        verify_conn = db.get_connection(db_path, key_file=self.key_a)
        try:
            row = verify_conn.execute(
                "SELECT username FROM local_credentials WHERE username = 'cliadmin'"
            ).fetchone()
            self.assertIsNotNone(row)
        finally:
            verify_conn.close()

    # ------------------------------------------------------------------
    # 3. Legacy v0 -> v3 migration on encrypted SQLCipher DB
    # ------------------------------------------------------------------

    def test_encrypted_legacy_v0_migration_creates_encrypted_snapshot(self) -> None:
        db_path = self.data_dir / "legacy_encrypted.db"
        key_a_hex = crypto.load_raw_key_hex(self.key_a, db_path=db_path)

        raw = crypto.open_sqlcipher_connection(db_path, key_a_hex, key_file=self.key_a)
        try:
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
                VALUES (1, 'Legacy Guide', 'admin', 'h', 's', '2025-01-01T00:00:00Z'),
                       (2, 'Legacy Learner', 'learner', 'h', 's', '2025-01-01T00:00:00Z');
                INSERT INTO endorsements (learner_id, skill_id, level_x2, approver_id, approver_was_admin, created_at)
                VALUES (2, 'safety-readiness.kitchen-safety', 6, 1, 1, '2025-01-02T00:00:00Z');
                """
            )
        finally:
            raw.close()

        # Run init_db with backup key configured: snapshot should be encrypted with backup key B!
        with mock.patch.dict(
            os.environ,
            {
                "WC_REQUIRE_ENCRYPTION": "1",
                "WC_DB_KEY_FILE": str(self.key_a),
                "WC_BACKUP_KEY_FILE": str(self.key_b),
            },
        ):
            migrated = db.init_db(db_path=db_path)
            try:
                self.assertEqual(migrations.get_user_version(migrated), migrations.LATEST_VERSION)
                users = migrated.execute("SELECT id, display_name, is_super_admin FROM users ORDER BY id").fetchall()
                self.assertEqual([(u["id"], u["display_name"], u["is_super_admin"]) for u in users], [
                    (1, "Legacy Guide", 1),
                    (2, "Legacy Learner", 0),
                ])
                ends = migrated.execute("SELECT learner_id, level_x2, approver_authority FROM endorsements").fetchall()
                self.assertEqual([(e["learner_id"], e["level_x2"], e["approver_authority"]) for e in ends], [
                    (2, 6, "guide"),
                ])
            finally:
                migrated.close()

        snaps = list(self.data_dir.glob(f"*.pre-v{migrations.LATEST_VERSION}-*.bak"))
        self.assertEqual(len(snaps), 1)
        snap = snaps[0]
        # Snapshot MUST be encrypted (NOT plaintext SQLite!) and 0o600
        self.assertFalse(crypto.is_plaintext_sqlite_file(snap))
        self.assertEqual(stat.S_IMODE(snap.stat().st_mode), 0o600)
        # Snapshot opens with backup key B (and has v0 user_version)
        key_b_hex = crypto.load_raw_key_hex(self.key_b, db_path=db_path)
        meta = crypto.verify_encrypted_db(snap, key_b_hex, expected_user_version=0)
        self.assertEqual(meta["integrity"], "ok")

    # ------------------------------------------------------------------
    # 4. Separate-key encrypted backups
    # ------------------------------------------------------------------

    def test_create_backup_archive_separate_key_manifest_and_packs(self) -> None:
        db_path = self.data_dir / "prod.db"
        self._seed_encrypted_db(db_path, self.key_a)

        # Add a local-custom pack file + a symlink that must be skipped
        custom_dir = self.packs_dir / "local-custom" / "domains" / "custom-dom"
        custom_dir.mkdir(parents=True)
        (custom_dir / "domain.json").write_text('{"id":"custom-dom"}\n', encoding="utf-8")
        outside_secret = self.tmp / "outside.txt"
        outside_secret.write_text("do-not-leak", encoding="utf-8")
        try:
            (custom_dir / "leak-link.txt").symlink_to(outside_secret)
        except OSError:
            pass

        conn = db.get_connection(db_path, key_file=self.key_a, require_encryption=True)
        try:
            # Missing backup key -> HTTP 503 ServiceUnavailableError
            with self.assertRaises(ServiceUnavailableError) as ctx:
                backups.create_backup_archive(conn, packs_dir=self.packs_dir)
            self.assertEqual(ctx.exception.status_code, 503)

            # Identical DB & backup keys -> refused with HTTP 503 ServiceUnavailableError
            with self.assertRaises(ServiceUnavailableError) as ctx2:
                backups.create_backup_archive(
                    conn, packs_dir=self.packs_dir, backup_key_file=self.key_a
                )
            self.assertEqual(ctx2.exception.status_code, 503)
            self.assertIn("distinct", str(ctx2.exception).lower())

            # Distinct backup key B -> succeeds
            zip_bytes, filename, manifest = backups.create_backup_archive(
                conn, packs_dir=self.packs_dir, backup_key_file=self.key_b
            )
            self.assertIsNotNone(zip_bytes)
            assert zip_bytes is not None
            self.assertTrue(filename.startswith("workcurriculum-backup-"))
            self.assertTrue(filename.endswith(".zip"))
            self.assertEqual(manifest["format_version"], 2)
            self.assertTrue(manifest["encrypted"])
            self.assertEqual(manifest["schema_version"], migrations.LATEST_VERSION)
            self.assertTrue(manifest["includes_local_custom_packs"])
            self.assertEqual(manifest["packs_files_count"], 1)

            with zipfile.ZipFile(io.BytesIO(zip_bytes), "r") as zf:
                names = set(zf.namelist())
                self.assertIn("backup-manifest.json", names)
                self.assertIn("workcurriculum.db", names)
                self.assertIn("packs/local-custom/domains/custom-dom/domain.json", names)
                self.assertNotIn("packs/local-custom/domains/custom-dom/leak-link.txt", names)

                db_bytes = zf.read("workcurriculum.db")
                self.assertNotEqual(db_bytes[:16], crypto.SQLITE_PLAINTEXT_HEADER)
                self.assertEqual(hashlib.sha256(db_bytes).hexdigest(), manifest["db_sha256"])

                # Extract to temp file and verify: fails with Key A, opens with Key B, user_version == 3
                extracted = self.tmp / "extracted_backup.db"
                extracted.write_bytes(db_bytes)
                key_a_hex = crypto.load_raw_key_hex(self.key_a)
                key_b_hex = crypto.load_raw_key_hex(self.key_b)
                with self.assertRaises(RuntimeError):
                    crypto.open_sqlcipher_connection(extracted, key_a_hex, readonly=True)
                vmeta = crypto.verify_encrypted_db(
                    extracted, key_b_hex, expected_user_version=migrations.LATEST_VERSION
                )
                self.assertEqual(vmeta["integrity"], "ok")

            # Streaming to output_path returns None for bytes and sets 0o600
            out_zip = self.backup_dir / "streamed.zip"
            out_bytes, out_name, out_manifest = backups.create_backup_archive(
                conn,
                packs_dir=self.packs_dir,
                backup_key_file=self.key_b,
                output_path=out_zip,
            )
            self.assertIsNone(out_bytes)
            self.assertEqual(out_name, "streamed.zip")
            self.assertTrue(out_zip.is_file())
            self.assertEqual(stat.S_IMODE(out_zip.stat().st_mode), 0o600)
            self.assertEqual(out_manifest["schema_version"], migrations.LATEST_VERSION)
        finally:
            conn.close()

    # ------------------------------------------------------------------
    # 5. End-to-end backup_db.py + restore_backup.py + tamper/zip-slip
    # ------------------------------------------------------------------

    def test_backup_cli_and_restore_end_to_end_key_a_to_b_to_c(self) -> None:
        src_db = self.data_dir / "source.db"
        seeded = self._seed_encrypted_db(src_db, self.key_a)

        # Create local-custom pack file
        custom_file = self.packs_dir / "local-custom" / "pack.json"
        custom_file.parent.mkdir(parents=True, exist_ok=True)
        custom_file.write_text('{"id":"local-custom","name":"Custom"}\n', encoding="utf-8")

        backup_zip = self.backup_dir / "workcurriculum-backup-20261212-120000.zip"
        rc = backup_db.main(
            [
                "--db",
                str(src_db),
                "--key-file",
                str(self.key_a),
                "--backup-key-file",
                str(self.key_b),
                "--packs-dir",
                str(self.packs_dir),
                "--output",
                str(backup_zip),
            ]
        )
        self.assertEqual(rc, 0)
        self.assertTrue(backup_zip.is_file())

        # Restore into a new target DB encrypted with Key C + restored packs dir
        restored_dir = self.tmp / "restored_data"
        restored_dir.mkdir(parents=True)
        restored_db = restored_dir / "workcurriculum.db"
        restored_packs = self.tmp / "restored_packs"

        rc_restore = restore_backup.main(
            [
                "--backup",
                str(backup_zip),
                "--backup-key-file",
                str(self.key_b),
                "--target-db",
                str(restored_db),
                "--target-key-file",
                str(self.key_c),
                "--packs-local-dir",
                str(restored_packs),
            ]
        )
        self.assertEqual(rc_restore, 0)
        self.assertTrue(restored_db.is_file())
        self.assertFalse(crypto.is_plaintext_sqlite_file(restored_db))
        self.assertEqual(stat.S_IMODE(restored_db.stat().st_mode), 0o600)

        # Backup key B must NOT open restored DB; target key C MUST open it and pass init_db()
        with self.assertRaises(RuntimeError):
            db.get_connection(restored_db, key_file=self.key_b, require_encryption=True)

        conn_c = db.init_db(db_path=restored_db, key_file=self.key_c, require_encryption=True)
        try:
            self.assertEqual(migrations.get_user_version(conn_c), migrations.LATEST_VERSION)
            users = conn_c.execute("SELECT display_name FROM users ORDER BY id").fetchall()
            self.assertEqual([u["display_name"] for u in users], ["Org Admin", "Alex Engineer"])
            standings = ledger.get_learner_achieved_levels(conn_c, seeded["member_id"])
            self.assertEqual(standings.get(seeded["skill_id"]), 3.0)
        finally:
            conn_c.close()

        # Verify local-custom pack restored cleanly
        restored_pack_json = restored_packs / "local-custom" / "pack.json"
        self.assertTrue(restored_pack_json.is_file())
        self.assertIn("local-custom", restored_pack_json.read_text(encoding="utf-8"))

        # Refuses overwrite without --force
        with self.assertRaises(FileExistsError):
            restore_backup.restore_backup(
                backup_path=backup_zip,
                target_db=restored_db,
                backup_key_file=self.key_b,
                target_key_file=self.key_c,
                force=False,
            )

        # Succeeds with --force and cleans stale -wal/-shm sidecars
        stale_wal = Path(f"{restored_db}-wal")
        stale_wal.write_bytes(b"stale-wal-garbage")
        restore_backup.restore_backup(
            backup_path=backup_zip,
            target_db=restored_db,
            backup_key_file=self.key_b,
            target_key_file=self.key_c,
            force=True,
        )
        self.assertFalse(stale_wal.exists())

        # Wrong backup key rejected
        with self.assertRaises(RuntimeError):
            restore_backup.restore_backup(
                backup_path=backup_zip,
                target_db=restored_dir / "wrong_key.db",
                backup_key_file=self.key_a,
                target_key_file=self.key_c,
            )

        # Tampered SHA-256 rejected
        tampered_zip = self.backup_dir / "tampered.zip"
        with zipfile.ZipFile(backup_zip, "r") as zin, zipfile.ZipFile(tampered_zip, "w") as zout:
            for item in zin.infolist():
                data = zin.read(item.filename)
                if item.filename == "backup-manifest.json":
                    m = json.loads(data.decode("utf-8"))
                    m["db_sha256"] = "0" * 64
                    data = json.dumps(m).encode("utf-8")
                zout.writestr(item, data)
        with self.assertRaises(RuntimeError) as ctx:
            restore_backup.restore_backup(
                backup_path=tampered_zip,
                target_db=restored_dir / "tampered.db",
                backup_key_file=self.key_b,
                target_key_file=self.key_c,
            )
        self.assertIn("checksum", str(ctx.exception).lower())

        # Zip-slip (../evil.txt) rejected
        slip_zip = self.backup_dir / "zipslip.zip"
        with zipfile.ZipFile(backup_zip, "r") as zin, zipfile.ZipFile(slip_zip, "w") as zout:
            for item in zin.infolist():
                zout.writestr(item, zin.read(item.filename))
            zout.writestr("../evil.txt", b"pwned")
        with self.assertRaises(ValueError) as ctx:
            restore_backup.restore_backup(
                backup_path=slip_zip,
                target_db=restored_dir / "slip.db",
                backup_key_file=self.key_b,
                target_key_file=self.key_c,
            )
        self.assertIn("traversal", str(ctx.exception).lower())

        # Symlink member in zip rejected
        sym_zip = self.backup_dir / "symlink.zip"
        with zipfile.ZipFile(backup_zip, "r") as zin, zipfile.ZipFile(sym_zip, "w") as zout:
            for item in zin.infolist():
                zout.writestr(item, zin.read(item.filename))
            zi = zipfile.ZipInfo("packs/local-custom/evil-link")
            zi.create_system = 3  # Unix
            zi.external_attr = (stat.S_IFLNK | 0o777) << 16
            zout.writestr(zi, "/etc/passwd")
        with self.assertRaises(ValueError) as ctx:
            restore_backup.restore_backup(
                backup_path=sym_zip,
                target_db=restored_dir / "sym.db",
                backup_key_file=self.key_b,
                target_key_file=self.key_c,
            )
        self.assertIn("symlink", str(ctx.exception).lower())

        # Plaintext restore flags rejected when WC_REQUIRE_ENCRYPTION=1
        with mock.patch.dict(os.environ, {"WC_REQUIRE_ENCRYPTION": "1"}):
            with self.assertRaises(RuntimeError):
                restore_backup.restore_backup(
                    backup_path=backup_zip,
                    target_db=restored_dir / "plain_forbidden.db",
                    backup_key_file=self.key_b,
                    allow_plaintext_target=True,
                )

    # ------------------------------------------------------------------
    # 6. scripts/rekey.py: generate-key, rotate, encrypt-plaintext
    # ------------------------------------------------------------------

    def test_rekey_generate_rotate_and_encrypt_plaintext(self) -> None:
        # --generate-key creates 0o600 64-hex key and refuses overwrite without --force
        gen_path = self.secrets_dir / "generated_key"
        self.assertEqual(rekey.main(["--generate-key", str(gen_path)]), 0)
        self.assertEqual(stat.S_IMODE(gen_path.stat().st_mode), 0o600)
        self.assertEqual(len(crypto.load_raw_key_hex(gen_path)), 64)
        self.assertEqual(rekey.main(["--generate-key", str(gen_path)]), 1)
        self.assertEqual(rekey.main(["--generate-key", str(gen_path), "--force"]), 0)

        # Rotate Key A -> Key D
        rot_db = self.data_dir / "rotate.db"
        seeded = self._seed_encrypted_db(rot_db, self.key_a)

        # Identical keys refused
        self.assertEqual(
            rekey.main(
                [
                    "--db",
                    str(rot_db),
                    "--old-key-file",
                    str(self.key_a),
                    "--new-key-file",
                    str(self.key_a),
                ]
            ),
            1,
        )

        # Valid rotation Key A -> Key D
        self.assertEqual(
            rekey.main(
                [
                    "--db",
                    str(rot_db),
                    "--old-key-file",
                    str(self.key_a),
                    "--new-key-file",
                    str(self.key_d),
                ]
            ),
            0,
        )
        self.assertFalse(crypto.is_plaintext_sqlite_file(rot_db))
        self.assertEqual(stat.S_IMODE(rot_db.stat().st_mode), 0o600)

        # Old Key A fails; New Key D opens with data and user_version == 3 intact
        with self.assertRaises(RuntimeError):
            db.get_connection(rot_db, key_file=self.key_a, require_encryption=True)
        conn_d = db.get_connection(rot_db, key_file=self.key_d, require_encryption=True)
        try:
            self.assertEqual(migrations.get_user_version(conn_d), migrations.LATEST_VERSION)
            standings = ledger.get_learner_achieved_levels(conn_d, seeded["member_id"])
            self.assertEqual(standings.get(seeded["skill_id"]), 3.0)
        finally:
            conn_d.close()

        # --encrypt-plaintext refuses an already-encrypted DB
        self.assertEqual(
            rekey.main(
                [
                    "--db",
                    str(rot_db),
                    "--encrypt-plaintext",
                    "--new-key-file",
                    str(self.key_a),
                ]
            ),
            1,
        )

        # --encrypt-plaintext upgrades plaintext SQLite DB (with WAL) cleanly
        plain_db = self.data_dir / "legacy_plain.db"
        pconn = db.init_db(db_path=plain_db, require_encryption=False)
        try:
            org.create_user(
                pconn,
                display_name="Plain Admin",
                email="plain@example.com",
                is_super_admin=True,
                username="plainadmin",
                password="PlaintextUpgradePass99!",
            )
        finally:
            pconn.close()
        self.assertTrue(crypto.is_plaintext_sqlite_file(plain_db))

        self.assertEqual(
            rekey.main(
                [
                    "--db",
                    str(plain_db),
                    "--encrypt-plaintext",
                    "--new-key-file",
                    str(self.key_c),
                ]
            ),
            0,
        )
        self.assertFalse(crypto.is_plaintext_sqlite_file(plain_db))
        self.assertEqual(stat.S_IMODE(plain_db.stat().st_mode), 0o600)

        econn = db.get_connection(plain_db, key_file=self.key_c, require_encryption=True)
        try:
            self.assertEqual(migrations.get_user_version(econn), migrations.LATEST_VERSION)
            names = [r["display_name"] for r in econn.execute("SELECT display_name FROM users").fetchall()]
            self.assertEqual(names, ["Plain Admin"])
        finally:
            econn.close()

    # ------------------------------------------------------------------
    # 7. Scheduled backups, retention pruning & BackupScheduler lifecycle
    # ------------------------------------------------------------------

    def test_scheduled_backup_retention_and_scheduler_lifecycle(self) -> None:
        db_path = self.data_dir / "sched.db"
        self._seed_encrypted_db(db_path, self.key_a)

        # Populate 5 old synthetic archives (60 days old) + 1 recent archive
        old_time = time.time() - (60 * 86400)
        for i in range(5):
            fake = self.backup_dir / f"workcurriculum-backup-2025010{i+1}-000000.zip"
            fake.write_bytes(b"old")
            os.utime(fake, (old_time + i, old_time + i))

        conn = db.get_connection(db_path, key_file=self.key_a, require_encryption=True)
        try:
            # With retention_days=30 and min_keep=3:
            # After creating 1 new archive, total=6 -> keeps 3 newest (1 new + 2 newest old) and prunes 3 oldest!
            res = backups.run_scheduled_backup(
                conn,
                self.backup_dir,
                packs_dir=self.packs_dir,
                backup_key_file=self.key_b,
                retention_days=30,
                min_keep=3,
            )
            self.assertTrue(res["manifest"]["encrypted"])
            self.assertEqual(res["pruned_count"], 3)
            remaining = backups.list_backup_archives(self.backup_dir)
            self.assertEqual(len(remaining), 3)

            # Verify security_events recorded scheduled_backup_completed
            ev = conn.execute(
                "SELECT event, meta_json FROM security_events WHERE event = 'scheduled_backup_completed' ORDER BY id DESC LIMIT 1"
            ).fetchone()
            self.assertIsNotNone(ev)
            meta = json.loads(ev["meta_json"])
            self.assertTrue(meta["encrypted"])
            self.assertEqual(meta["pruned"], 3)

            # BackupScheduler.from_env returns None when WC_BACKUP_DIR unset
            self.assertIsNone(backups.BackupScheduler.from_env(conn))

            # Start/tick/stop lifecycle on fresh scheduler dir
            sched_dir = self.tmp / "sched_out"
            scheduler = backups.BackupScheduler(
                conn,
                sched_dir,
                packs_dir=self.packs_dir,
                backup_key_file=self.key_b,
                interval_hours=24.0,
                retention_days=30,
                min_keep=7,
                run_on_start=True,
                startup_delay_seconds=0.01,
            )
            self.assertTrue(scheduler.start())
            self.assertFalse(scheduler.start())  # idempotent
            deadline = time.monotonic() + 5.0
            while scheduler.run_count < 1 and time.monotonic() < deadline:
                time.sleep(0.05)
            scheduler.stop(timeout=3.0)
            self.assertGreaterEqual(scheduler.run_count, 1)
            self.assertIsNone(scheduler.last_error)
            self.assertEqual(len(backups.list_backup_archives(sched_dir)), 1)

            # Error handling: missing backup key logs failure without crashing thread
            bad_scheduler = backups.BackupScheduler(
                conn,
                self.tmp / "sched_fail",
                packs_dir=self.packs_dir,
                backup_key_file=self.secrets_dir / "nonexistent_backup_key",
                run_on_start=False,
            )
            self.assertIsNone(bad_scheduler.run_once())
            self.assertEqual(bad_scheduler.last_error, "ServiceUnavailableError")
        finally:
            conn.close()

    def test_security_audit_regressions_fifo_symlink_manifest_and_legacy_restore(self) -> None:
        # 1. Non-regular key file (FIFO) and oversized key file are rejected without hanging/OOM
        fifo_path = self.secrets_dir / "fifo_key"
        os.mkfifo(str(fifo_path))
        with self.assertRaises(RuntimeError) as fifo_ctx:
            crypto.load_raw_key_hex(fifo_path)
        self.assertIn("regular", str(fifo_ctx.exception).lower())

        big_key = self.secrets_dir / "huge_key"
        big_key.write_bytes(b"a" * 4096)
        with self.assertRaises(RuntimeError) as big_ctx:
            crypto.load_raw_key_hex(big_key)
        self.assertIn("large", str(big_ctx.exception).lower())

        # 2. Symlink located inside DB data dir pointing outside is refused
        sym_in_data = self.data_dir / "key_link"
        sym_in_data.symlink_to(self.key_a)
        with self.assertRaises(RuntimeError):
            crypto.load_raw_key_hex(sym_in_data, db_path=self.data_dir / "workcurriculum.db")

        # 3. Restore of a legacy (pre-v3) encrypted backup leaves zero orphaned .bak snapshots
        legacy_dir = self.tmp / "legacy_src"
        legacy_dir.mkdir()
        legacy_db = legacy_dir / "legacy.db"
        lconn = crypto.open_sqlcipher_connection(legacy_db, crypto.load_raw_key_hex(self.key_b))
        try:
            lconn.executescript(
                """
                CREATE TABLE users (
                  id INTEGER PRIMARY KEY AUTOINCREMENT,
                  name TEXT NOT NULL UNIQUE,
                  role TEXT NOT NULL CHECK(role IN ('admin', 'learner')),
                  pin_hash TEXT NOT NULL,
                  theme_id TEXT DEFAULT 'atlas',
                  theme_mode TEXT DEFAULT 'dark',
                  accent_color TEXT DEFAULT '#1F8A88',
                  created_at TEXT NOT NULL
                );
                CREATE TABLE sessions (token TEXT PRIMARY KEY, user_id INTEGER NOT NULL, created_at TEXT NOT NULL, expires_at TEXT NOT NULL);
                CREATE TABLE revocation_batches (id INTEGER PRIMARY KEY AUTOINCREMENT, mode TEXT NOT NULL CHECK(mode IN ('single','pair')), target_approver_a INTEGER, target_approver_b INTEGER, skill_id TEXT, since_ts TEXT, until_ts TEXT, reason TEXT NOT NULL DEFAULT '', created_by_admin_id INTEGER, created_at TEXT NOT NULL, undone_at TEXT, undone_by_admin_id INTEGER);
                CREATE TABLE endorsements (id INTEGER PRIMARY KEY AUTOINCREMENT, learner_id INTEGER NOT NULL, skill_id TEXT NOT NULL, level_x2 INTEGER NOT NULL, approver_id INTEGER NOT NULL, approver_was_admin INTEGER NOT NULL, created_at TEXT NOT NULL, revoked_by_batch_id INTEGER);
                CREATE TABLE active_skills (user_id INTEGER NOT NULL, skill_id TEXT NOT NULL, pinned_at TEXT NOT NULL, PRIMARY KEY (user_id, skill_id));
                CREATE TABLE placement_submissions (id INTEGER PRIMARY KEY AUTOINCREMENT, learner_id INTEGER NOT NULL, domain_id TEXT NOT NULL, proposals_json TEXT NOT NULL, status TEXT NOT NULL, created_at TEXT NOT NULL, reviewed_by_admin_id INTEGER, reviewed_at TEXT);
                INSERT INTO users (name, role, pin_hash, created_at) VALUES ('Legacy Admin', 'admin', 'legacy', '2026-01-01T00:00:00Z');
                PRAGMA user_version = 0;
                """
            )
            lconn.commit()
        finally:
            lconn.close()

        restored_dir = self.tmp / "legacy_restored"
        restored_db = restored_dir / "workcurriculum.db"
        res = restore_backup.restore_backup(
            backup_path=legacy_db,
            target_db=restored_db,
            backup_key_file=self.key_b,
            target_key_file=self.key_c,
        )
        self.assertEqual(res["schema_version"], migrations.LATEST_VERSION)
        self.assertEqual(list(restored_dir.glob("*.bak")), [])

        # 4. Oversized manifest in backup zip is rejected without OOM
        bomb_zip = self.tmp / "manifest_bomb.zip"
        with zipfile.ZipFile(bomb_zip, "w", compression=zipfile.ZIP_DEFLATED) as zf:
            zf.write(legacy_db, arcname="workcurriculum.db")
            zf.writestr("backup-manifest.json", " " * (restore_backup.MAX_MANIFEST_BYTES + 1024))
        with self.assertRaises(RuntimeError) as mctx:
            restore_backup.restore_backup(
                backup_path=bomb_zip,
                target_db=self.tmp / "bomb_target" / "workcurriculum.db",
                backup_key_file=self.key_b,
                target_key_file=self.key_c,
            )
        self.assertIn("manifest", str(mctx.exception).lower())

        # 5. Restoring a zip with packs/local-custom/ without --packs-local-dir reports packs_files_skipped
        pack_zip = self.tmp / "with_packs.zip"
        with zipfile.ZipFile(pack_zip, "w", compression=zipfile.ZIP_DEFLATED) as zf:
            zf.write(legacy_db, arcname="workcurriculum.db")
            zf.writestr("packs/local-custom/domains/d/skills/s.json", '{"id":"d.s"}')
        res_skip = restore_backup.restore_backup(
            backup_path=pack_zip,
            target_db=self.tmp / "skip_packs" / "workcurriculum.db",
            backup_key_file=self.key_b,
            target_key_file=self.key_c,
        )
        self.assertEqual(res_skip["packs_files_skipped"], 1)


if __name__ == "__main__":
    unittest.main()
