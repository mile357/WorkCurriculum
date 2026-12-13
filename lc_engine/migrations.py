"""Ordered, `PRAGMA user_version`-driven SQLite schema migrations.

Each migration is a small idempotent function that runs inside one transaction and
bumps `PRAGMA user_version` on success. Before upgrading an existing, non-empty
file-backed database, an automatic consistent `.backup()` snapshot is written next
to the DB file (`<db>.pre-v<target>-<UTC timestamp>.bak`) so a failed or unwanted
upgrade can always be rolled back by hand.

Migration v3 uses SQLite's 12-step table-rebuild pattern (`PRAGMA foreign_keys = OFF`
outside the transaction, rebuild inside `BEGIN IMMEDIATE`, `PRAGMA foreign_key_check`,
`COMMIT`, `PRAGMA foreign_keys = ON`) to upgrade legacy LifeCurriculum schemas cleanly
to the WorkCurriculum v3 workplace schema.
"""

from __future__ import annotations

import hmac
import json
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable, List, Optional, Tuple, Union

from lc_engine.crypto import (
    export_encrypted_db,
    export_plaintext_db,
    get_connection_key_file,
    is_connection_encrypted,
    load_raw_key_hex,
    resolve_backup_key_file,
    resolve_db_key_file,
)

LATEST_VERSION = 6

# Keys that only ever fed the retired XP / Character Level / Rank celebration engine
# (plus the 24h "Celebrate" replay record, retired with it).
LEGACY_XP_CELEBRATION_KEYS = ("home_seen_level", "home_seen_rank_title", "last_celebration")


def get_user_version(conn: sqlite3.Connection) -> int:
    row = conn.execute("PRAGMA user_version").fetchone()
    return int(row[0]) if row is not None else 0


def _set_user_version(conn: sqlite3.Connection, version: int) -> None:
    # PRAGMA does not accept bound parameters; version is always a trusted int.
    conn.execute(f"PRAGMA user_version = {int(version)}")


def _table_exists(conn: sqlite3.Connection, name: str) -> bool:
    row = conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = ?", (name,)
    ).fetchone()
    return row is not None


def _column_names(conn: sqlite3.Connection, table: str) -> set:
    return {row[1] for row in conn.execute(f"PRAGMA table_info({table})").fetchall()}


# ---------------------------------------------------------------------------
# Migration steps
# ---------------------------------------------------------------------------


def _migration_v1(conn: sqlite3.Connection) -> None:
    """Baseline: ensure legacy v0/v1 columns/tables exist + one-time pending-placement dedupe."""
    user_cols = _column_names(conn, "users")
    if "celebrations_json" not in user_cols:
        conn.execute("ALTER TABLE users ADD COLUMN celebrations_json TEXT DEFAULT NULL")
    if "archived_at" not in user_cols:
        conn.execute("ALTER TABLE users ADD COLUMN archived_at TEXT DEFAULT NULL")

    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS pin_rate_limits (
          user_id INTEGER PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE,
          failures INTEGER NOT NULL DEFAULT 0,
          locked_until REAL NOT NULL DEFAULT 0
        )
        """
    )
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS curriculum_overrides (
          entity_type TEXT NOT NULL CHECK(entity_type IN ('domain', 'skill')),
          entity_id TEXT NOT NULL,
          pack_id TEXT NOT NULL,
          disabled INTEGER NOT NULL DEFAULT 0,
          override_json TEXT,
          base_hash TEXT,
          updated_at TEXT NOT NULL,
          PRIMARY KEY (entity_type, entity_id)
        )
        """
    )
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS pack_sources (
          pack_id TEXT PRIMARY KEY,
          repo_url TEXT NOT NULL,
          branch TEXT NOT NULL DEFAULT 'main',
          subpath TEXT NOT NULL DEFAULT '',
          last_synced_at TEXT,
          last_commit_sha TEXT,
          file_hashes_json TEXT NOT NULL DEFAULT '{}'
        )
        """
    )
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS pack_settings (
          pack_id TEXT PRIMARY KEY,
          disabled INTEGER NOT NULL DEFAULT 0,
          updated_at TEXT NOT NULL
        )
        """
    )
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS user_tree_preferences (
          user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
          tree_id TEXT NOT NULL,
          visible INTEGER NOT NULL CHECK(visible IN (0, 1)),
          updated_at TEXT NOT NULL,
          PRIMARY KEY (user_id, tree_id)
        )
        """
    )
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_user_tree_prefs_user ON user_tree_preferences(user_id)"
    )

    # One-time cleanup of legacy duplicate pending placement rows per (learner_id, domain_id).
    conn.execute(
        """
        DELETE FROM placement_submissions
        WHERE status = 'pending'
          AND id NOT IN (
              SELECT MAX(id)
              FROM placement_submissions
              WHERE status = 'pending'
              GROUP BY learner_id, domain_id
          )
        """
    )


def strip_legacy_celebration_keys(raw: Optional[str]) -> Tuple[Optional[str], bool]:
    """Return (cleaned_json, changed) with retired XP celebration keys removed."""
    if not raw:
        return raw, False
    try:
        parsed = json.loads(raw)
    except (TypeError, ValueError):
        return raw, False
    if not isinstance(parsed, dict):
        return raw, False
    changed = False
    for key in LEGACY_XP_CELEBRATION_KEYS:
        if key in parsed:
            parsed.pop(key, None)
            changed = True
    if not changed:
        return raw, False
    return json.dumps(parsed, separators=(",", ":")), True


def _migration_v2(conn: sqlite3.Connection) -> None:
    """De-gamification: strip dead XP level/rank watermark keys from users.celebrations_json."""
    rows = conn.execute(
        "SELECT id, celebrations_json FROM users WHERE celebrations_json IS NOT NULL"
    ).fetchall()
    for row in rows:
        cleaned, changed = strip_legacy_celebration_keys(row[1])
        if changed:
            conn.execute(
                "UPDATE users SET celebrations_json = ? WHERE id = ?", (cleaned, row[0])
            )


def _ensure_v3_support_tables_and_indexes(conn: sqlite3.Connection) -> None:
    """Idempotently create all v3 auxiliary tables and indexes."""
    statements = [
        """
        CREATE TABLE IF NOT EXISTS user_identities (
          provider TEXT NOT NULL CHECK(provider IN ('entra', 'local')),
          subject TEXT NOT NULL,
          user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
          created_at TEXT NOT NULL,
          last_login_at TEXT,
          PRIMARY KEY (provider, subject)
        )
        """,
        """
        CREATE TABLE IF NOT EXISTS local_credentials (
          user_id INTEGER PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE,
          username TEXT NOT NULL UNIQUE COLLATE NOCASE,
          password_hash TEXT NOT NULL,
          totp_secret TEXT,
          totp_enabled_at TEXT,
          totp_last_step INTEGER,
          recovery_codes_json TEXT,
          must_change INTEGER NOT NULL DEFAULT 0,
          updated_at TEXT NOT NULL
        )
        """,
        """
        CREATE TABLE IF NOT EXISTS auth_throttle (
          key TEXT PRIMARY KEY,
          failures INTEGER NOT NULL DEFAULT 0,
          locked_until REAL NOT NULL DEFAULT 0
        )
        """,
        """
        CREATE TABLE IF NOT EXISTS oidc_auth_states (
          state TEXT PRIMARY KEY,
          nonce TEXT NOT NULL,
          code_verifier TEXT NOT NULL,
          created_at REAL NOT NULL,
          expires_at REAL NOT NULL
        )
        """,
        """
        CREATE TABLE IF NOT EXISTS mfa_challenges (
          token_hash TEXT PRIMARY KEY,
          user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
          created_at REAL NOT NULL,
          expires_at REAL NOT NULL
        )
        """,
        """
        CREATE TABLE IF NOT EXISTS visibility_grants (
          id INTEGER PRIMARY KEY AUTOINCREMENT,
          viewer_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
          subject_root_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
          include_subtree INTEGER NOT NULL DEFAULT 1 CHECK(include_subtree IN (0, 1)),
          granted_by INTEGER REFERENCES users(id) ON DELETE SET NULL,
          created_at TEXT NOT NULL,
          expires_at TEXT NOT NULL,
          revoked_at TEXT DEFAULT NULL
        )
        """,
        """
        CREATE TABLE IF NOT EXISTS signoff_requests (
          id INTEGER PRIMARY KEY AUTOINCREMENT,
          learner_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
          skill_id TEXT NOT NULL,
          target_level_x2 INTEGER NOT NULL CHECK(target_level_x2 BETWEEN 1 AND 8),
          approver_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
          status TEXT NOT NULL CHECK(status IN ('pending', 'approved', 'declined', 'cancelled', 'expired')),
          created_at TEXT NOT NULL,
          expires_at TEXT NOT NULL,
          resolved_at TEXT DEFAULT NULL,
          endorsement_id INTEGER REFERENCES endorsements(id)
        )
        """,
        """
        CREATE TABLE IF NOT EXISTS security_events (
          id INTEGER PRIMARY KEY AUTOINCREMENT,
          at TEXT NOT NULL,
          actor_id INTEGER,
          event TEXT NOT NULL,
          subject_id INTEGER,
          meta_json TEXT NOT NULL DEFAULT '{}'
        )
        """,
        """
        CREATE TABLE IF NOT EXISTS app_meta (
          key TEXT PRIMARY KEY,
          value TEXT NOT NULL,
          updated_at TEXT NOT NULL
        )
        """,
        "CREATE INDEX IF NOT EXISTS idx_users_manager ON users(manager_id)",
        "CREATE INDEX IF NOT EXISTS idx_users_email ON users(email)",
        "CREATE INDEX IF NOT EXISTS idx_user_identities_user ON user_identities(user_id)",
        "CREATE INDEX IF NOT EXISTS idx_sessions_user_id ON sessions(user_id)",
        "CREATE INDEX IF NOT EXISTS idx_sessions_expires_at ON sessions(expires_at)",
        "CREATE INDEX IF NOT EXISTS idx_visibility_grants_viewer ON visibility_grants(viewer_id, expires_at, revoked_at)",
        "CREATE INDEX IF NOT EXISTS idx_endorsements_learner_skill ON endorsements(learner_id, skill_id)",
        "CREATE INDEX IF NOT EXISTS idx_endorsements_approver ON endorsements(approver_id)",
        "CREATE INDEX IF NOT EXISTS idx_endorsements_batch ON endorsements(revoked_by_batch_id)",
        "CREATE INDEX IF NOT EXISTS idx_endorsements_skill ON endorsements(skill_id)",
        "CREATE INDEX IF NOT EXISTS idx_signoff_requests_approver ON signoff_requests(approver_id, status, expires_at)",
        "CREATE INDEX IF NOT EXISTS idx_signoff_requests_learner ON signoff_requests(learner_id, status, expires_at)",
        "CREATE INDEX IF NOT EXISTS idx_security_events_at ON security_events(at DESC, id DESC)",
        "CREATE INDEX IF NOT EXISTS idx_placements_status ON placement_submissions(status, created_at)",
        "CREATE INDEX IF NOT EXISTS idx_placements_learner ON placement_submissions(learner_id)",
        "CREATE INDEX IF NOT EXISTS idx_user_tree_prefs_user ON user_tree_preferences(user_id)",
    ]
    for stmt in statements:
        conn.execute(stmt)


def _migration_v3(conn: sqlite3.Connection) -> None:
    """Milestone 2 workplace identity, hierarchy, authority, and signoff_requests rebuild."""
    user_cols = _column_names(conn, "users")
    if "display_name" not in user_cols:
        # 1. Rebuild users
        conn.execute(
            """
            CREATE TABLE users_new (
              id INTEGER PRIMARY KEY AUTOINCREMENT,
              display_name TEXT NOT NULL,
              email TEXT COLLATE NOCASE,
              job_title TEXT NOT NULL DEFAULT '',
              manager_id INTEGER REFERENCES users(id) ON DELETE SET NULL,
              is_super_admin INTEGER NOT NULL DEFAULT 0 CHECK(is_super_admin IN (0, 1)),
              can_author_curricula INTEGER NOT NULL DEFAULT 0 CHECK(can_author_curricula IN (0, 1)),
              mentor_listing_opt_in INTEGER NOT NULL DEFAULT 0 CHECK(mentor_listing_opt_in IN (0, 1)),
              theme_id TEXT DEFAULT 'atlas',
              theme_mode TEXT DEFAULT 'dark',
              accent_color TEXT DEFAULT '#1F8A88',
              celebrations_json TEXT DEFAULT NULL,
              archived_at TEXT DEFAULT NULL,
              created_at TEXT NOT NULL,
              updated_at TEXT NOT NULL
            )
            """
        )
        conn.execute(
            """
            INSERT INTO users_new (
              id, display_name, email, job_title, manager_id,
              is_super_admin, can_author_curricula, mentor_listing_opt_in,
              theme_id, theme_mode, accent_color, celebrations_json,
              archived_at, created_at, updated_at
            )
            SELECT
              id,
              name,
              NULL,
              '',
              NULL,
              CASE WHEN role = 'admin' THEN 1 ELSE 0 END,
              0,
              0,
              COALESCE(theme_id, 'atlas'),
              COALESCE(theme_mode, 'dark'),
              COALESCE(accent_color, '#1F8A88'),
              celebrations_json,
              archived_at,
              created_at,
              created_at
            FROM users
            """
        )
        conn.execute("DROP TABLE users")
        conn.execute("ALTER TABLE users_new RENAME TO users")

    # 2. Rebuild sessions (drop old PIN sessions on upgrade)
    session_cols = _column_names(conn, "sessions") if _table_exists(conn, "sessions") else set()
    if "idle_expires_at" not in session_cols:
        conn.execute("DROP TABLE IF EXISTS sessions")
        conn.execute(
            """
            CREATE TABLE sessions (
              token_hash TEXT PRIMARY KEY,
              user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
              auth_method TEXT NOT NULL DEFAULT 'local',
              created_at TEXT NOT NULL,
              last_seen_at TEXT NOT NULL,
              idle_expires_at TEXT NOT NULL,
              expires_at TEXT NOT NULL
            )
            """
        )

    # 3. Drop legacy pin_rate_limits
    conn.execute("DROP TABLE IF EXISTS pin_rate_limits")

    # 4. Rebuild revocation_batches with ON DELETE SET NULL nullable admin/approver FKs
    rb_cols = _column_names(conn, "revocation_batches") if _table_exists(conn, "revocation_batches") else set()
    if rb_cols:
        conn.execute(
            """
            CREATE TABLE revocation_batches_new (
              id INTEGER PRIMARY KEY AUTOINCREMENT,
              mode TEXT NOT NULL CHECK(mode IN ('single', 'pair')),
              target_approver_a INTEGER REFERENCES users(id) ON DELETE SET NULL,
              target_approver_b INTEGER REFERENCES users(id) ON DELETE SET NULL,
              skill_id TEXT,
              since_ts TEXT,
              until_ts TEXT,
              reason TEXT NOT NULL DEFAULT '',
              created_by_admin_id INTEGER REFERENCES users(id) ON DELETE SET NULL,
              created_at TEXT NOT NULL,
              undone_at TEXT,
              undone_by_admin_id INTEGER REFERENCES users(id) ON DELETE SET NULL
            )
            """
        )
        conn.execute(
            """
            INSERT INTO revocation_batches_new (
              id, mode, target_approver_a, target_approver_b, skill_id,
              since_ts, until_ts, reason, created_by_admin_id,
              created_at, undone_at, undone_by_admin_id
            )
            SELECT
              id, mode, target_approver_a, target_approver_b, skill_id,
              since_ts, until_ts, reason, created_by_admin_id,
              created_at, undone_at, undone_by_admin_id
            FROM revocation_batches
            """
        )
        conn.execute("DROP TABLE revocation_batches")
        conn.execute("ALTER TABLE revocation_batches_new RENAME TO revocation_batches")

    # 5. Rebuild endorsements with nullable approver_id (ON DELETE SET NULL) & approver_authority
    end_cols = _column_names(conn, "endorsements") if _table_exists(conn, "endorsements") else set()
    if "approver_authority" not in end_cols:
        conn.execute(
            """
            CREATE TABLE endorsements_new (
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
        conn.execute(
            """
            INSERT INTO endorsements_new (
              id, learner_id, skill_id, level_x2,
              approver_id, approver_authority, created_at, revoked_by_batch_id
            )
            SELECT
              id, learner_id, skill_id, level_x2,
              approver_id,
              CASE WHEN approver_was_admin = 1 THEN 'guide' ELSE 'peer' END,
              created_at,
              revoked_by_batch_id
            FROM endorsements
            """
        )
        conn.execute("DROP TABLE endorsements")
        conn.execute("ALTER TABLE endorsements_new RENAME TO endorsements")

    # 6. Rebuild placement_submissions with ON DELETE SET NULL reviewed_by_admin_id
    ps_cols = _column_names(conn, "placement_submissions") if _table_exists(conn, "placement_submissions") else set()
    if ps_cols:
        conn.execute(
            """
            CREATE TABLE placement_submissions_new (
              id INTEGER PRIMARY KEY AUTOINCREMENT,
              learner_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
              domain_id TEXT NOT NULL,
              proposals_json TEXT NOT NULL,
              status TEXT NOT NULL CHECK(status IN ('pending', 'reviewed')),
              created_at TEXT NOT NULL,
              reviewed_by_admin_id INTEGER REFERENCES users(id) ON DELETE SET NULL,
              reviewed_at TEXT
            )
            """
        )
        conn.execute(
            """
            INSERT INTO placement_submissions_new (
              id, learner_id, domain_id, proposals_json, status,
              created_at, reviewed_by_admin_id, reviewed_at
            )
            SELECT
              id, learner_id, domain_id, proposals_json, status,
              created_at, reviewed_by_admin_id, reviewed_at
            FROM placement_submissions
            """
        )
        conn.execute("DROP TABLE placement_submissions")
        conn.execute("ALTER TABLE placement_submissions_new RENAME TO placement_submissions")

    # 7. Create all new v3 tables and indexes
    _ensure_v3_support_tables_and_indexes(conn)


def _migration_v4(conn: sqlite3.Connection) -> None:
    """Milestone 4: endorsements.skill_hash + encrypted DB-stored packs and assignments."""
    if _table_exists(conn, "endorsements"):
        end_cols = _column_names(conn, "endorsements")
        if "skill_hash" not in end_cols:
            conn.execute("ALTER TABLE endorsements ADD COLUMN skill_hash TEXT DEFAULT NULL")

    statements = [
        """
        CREATE TABLE IF NOT EXISTS db_packs (
          pack_id TEXT PRIMARY KEY,
          scope TEXT NOT NULL CHECK(scope IN ('shared_db', 'individual')),
          owner_user_id INTEGER REFERENCES users(id) ON DELETE CASCADE,
          name TEXT NOT NULL,
          version TEXT NOT NULL DEFAULT '1.0.0',
          description TEXT NOT NULL DEFAULT '',
          tree_id TEXT NOT NULL,
          tree_name TEXT NOT NULL,
          tree_description TEXT NOT NULL DEFAULT '',
          ring_titles_json TEXT NOT NULL DEFAULT '{}',
          ring_horizon_label TEXT NOT NULL DEFAULT '',
          metadata_json TEXT NOT NULL DEFAULT '{}',
          revision INTEGER NOT NULL DEFAULT 1,
          disabled INTEGER NOT NULL DEFAULT 0 CHECK(disabled IN (0, 1)),
          created_by INTEGER REFERENCES users(id) ON DELETE SET NULL,
          updated_by INTEGER REFERENCES users(id) ON DELETE SET NULL,
          created_at TEXT NOT NULL,
          updated_at TEXT NOT NULL
        )
        """,
        """
        CREATE TABLE IF NOT EXISTS db_pack_entities (
          pack_id TEXT NOT NULL REFERENCES db_packs(pack_id) ON DELETE CASCADE,
          entity_type TEXT NOT NULL CHECK(entity_type IN ('domain', 'skill', 'quiz', 'icon')),
          entity_id TEXT NOT NULL,
          payload_json TEXT NOT NULL,
          content_hash TEXT NOT NULL,
          disabled INTEGER NOT NULL DEFAULT 0 CHECK(disabled IN (0, 1)),
          updated_at TEXT NOT NULL,
          PRIMARY KEY (pack_id, entity_type, entity_id)
        )
        """,
        """
        CREATE TABLE IF NOT EXISTS curriculum_assignments (
          id INTEGER PRIMARY KEY AUTOINCREMENT,
          pack_id TEXT NOT NULL REFERENCES db_packs(pack_id) ON DELETE CASCADE,
          target_type TEXT NOT NULL CHECK(target_type IN ('org', 'user', 'subtree')),
          target_user_id INTEGER REFERENCES users(id) ON DELETE CASCADE,
          assigned_by INTEGER REFERENCES users(id) ON DELETE SET NULL,
          created_at TEXT NOT NULL,
          revoked_at TEXT DEFAULT NULL
        )
        """,
        "CREATE INDEX IF NOT EXISTS idx_db_packs_owner ON db_packs(owner_user_id)",
        "CREATE INDEX IF NOT EXISTS idx_db_packs_scope ON db_packs(scope)",
        "CREATE INDEX IF NOT EXISTS idx_db_pack_entities_pack ON db_pack_entities(pack_id)",
        "CREATE INDEX IF NOT EXISTS idx_curriculum_assignments_pack ON curriculum_assignments(pack_id)",
        "CREATE INDEX IF NOT EXISTS idx_curriculum_assignments_target_user ON curriculum_assignments(target_user_id)",
    ]
    for stmt in statements:
        conn.execute(stmt)


def _migration_v5(conn: sqlite3.Connection) -> None:
    """Multi-provider OIDC: widen user_identities.provider and bind oidc_auth_states to provider."""
    if _table_exists(conn, "user_identities"):
        conn.execute(
            """
            CREATE TABLE user_identities_new (
              provider TEXT NOT NULL CHECK(provider IN ('entra', 'google', 'oidc', 'local')),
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
            INSERT INTO user_identities_new (provider, subject, user_id, created_at, last_login_at)
            SELECT provider, subject, user_id, created_at, last_login_at
            FROM user_identities
            """
        )
        conn.execute("DROP TABLE user_identities")
        conn.execute("ALTER TABLE user_identities_new RENAME TO user_identities")
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_user_identities_user ON user_identities(user_id)"
        )

    if _table_exists(conn, "oidc_auth_states"):
        cols = _column_names(conn, "oidc_auth_states")
        if "provider" not in cols:
            conn.execute(
                "ALTER TABLE oidc_auth_states ADD COLUMN provider TEXT NOT NULL DEFAULT 'entra'"
            )


def _migration_v6(conn: sqlite3.Connection) -> None:
    """Security & schema parity hardening:
    - Add `browser_binding_hash` to `oidc_auth_states` (OIDC Login CSRF cookie binding)
    - Add `totp_pending_secret` to `local_credentials` (server-bound TOTP setup secret)
    - Add `purged_approver_token` to `endorsements` (single purged peer cannot self-quorum)
    - Ensure `active_skills` carries `REFERENCES users(id) ON DELETE CASCADE` (v0 parity)
    - Add partial unique index `idx_users_email_unique` when no duplicate emails exist
    """
    if _table_exists(conn, "oidc_auth_states"):
        cols = _column_names(conn, "oidc_auth_states")
        if "browser_binding_hash" not in cols:
            conn.execute(
                "ALTER TABLE oidc_auth_states ADD COLUMN browser_binding_hash TEXT NOT NULL DEFAULT ''"
            )

    if _table_exists(conn, "local_credentials"):
        cols = _column_names(conn, "local_credentials")
        if "totp_pending_secret" not in cols:
            conn.execute("ALTER TABLE local_credentials ADD COLUMN totp_pending_secret TEXT DEFAULT NULL")

    if _table_exists(conn, "endorsements"):
        cols = _column_names(conn, "endorsements")
        if "purged_approver_token" not in cols:
            conn.execute(
                "ALTER TABLE endorsements ADD COLUMN purged_approver_token TEXT DEFAULT NULL"
            )

    # Ensure `active_skills` has ON DELETE CASCADE FK on databases upgraded from v0.
    if _table_exists(conn, "active_skills"):
        fk_rows = conn.execute("PRAGMA foreign_key_list(active_skills)").fetchall()
        has_user_fk = any(
            str(r[2] or "").lower() == "users" and str(r[3] or "").lower() == "user_id"
            for r in fk_rows
        )
        if not has_user_fk:
            conn.execute(
                """
                CREATE TABLE active_skills_v6_new (
                  user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                  skill_id TEXT NOT NULL,
                  pinned_at TEXT NOT NULL,
                  PRIMARY KEY (user_id, skill_id)
                )
                """
            )
            conn.execute(
                """
                INSERT OR IGNORE INTO active_skills_v6_new (user_id, skill_id, pinned_at)
                SELECT a.user_id, a.skill_id, a.pinned_at
                FROM active_skills a
                JOIN users u ON u.id = a.user_id
                """
            )
            conn.execute("DROP TABLE active_skills")
            conn.execute("ALTER TABLE active_skills_v6_new RENAME TO active_skills")

    # Enforce case-insensitive email uniqueness at the DB layer if no legacy duplicates conflict.
    if _table_exists(conn, "users"):
        dup = conn.execute(
            """
            SELECT lower(email)
            FROM users
            WHERE email IS NOT NULL
            GROUP BY lower(email)
            HAVING COUNT(*) > 1
            LIMIT 1
            """
        ).fetchone()
        if dup is None:
            conn.execute(
                "CREATE UNIQUE INDEX IF NOT EXISTS idx_users_email_unique ON users(lower(email)) WHERE email IS NOT NULL"
            )


MIGRATIONS: List[Tuple[int, Callable[[sqlite3.Connection], None]]] = [
    (1, _migration_v1),
    (2, _migration_v2),
    (3, _migration_v3),
    (4, _migration_v4),
    (5, _migration_v5),
    (6, _migration_v6),
]


# ---------------------------------------------------------------------------
# Runner
# ---------------------------------------------------------------------------


def _is_file_db(db_path: Optional[Union[str, Path]]) -> bool:
    if db_path is None:
        return False
    path_str = str(db_path)
    return bool(path_str) and path_str != ":memory:" and not path_str.startswith("file:")


def create_pre_migration_snapshot(
    conn: sqlite3.Connection, db_path: Union[str, Path], target_version: int
) -> Path:
    """Write a consistent pre-migration snapshot alongside the DB file.

    Encrypted SQLCipher connections NEVER write plaintext snapshots: they export via
    `sqlcipher_export` using the backup key (when configured and distinct) or the
    primary DB key, with `0o600` permissions and ciphertext header verification.
    """
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")
    base = Path(str(db_path))
    snap = base.with_name(f"{base.name}.pre-v{int(target_version)}-{stamp}.bak")
    counter = 1
    while snap.exists():
        snap = base.with_name(f"{base.name}.pre-v{int(target_version)}-{stamp}-{counter}.bak")
        counter += 1

    if is_connection_encrypted(conn):
        primary_key_file = get_connection_key_file(conn) or resolve_db_key_file()
        primary_key_hex = (
            load_raw_key_hex(primary_key_file, db_path=base, label="DB key")
            if primary_key_file is not None
            else None
        )
        snap_key_hex: Optional[str] = None
        backup_key_file = resolve_backup_key_file()
        if backup_key_file is not None and backup_key_file.is_file():
            try:
                candidate = load_raw_key_hex(backup_key_file, db_path=base, label="backup key")
                if primary_key_hex is None or not hmac.compare_digest(primary_key_hex, candidate):
                    snap_key_hex = candidate
            except RuntimeError:
                snap_key_hex = None
        if snap_key_hex is None:
            if primary_key_hex is None:
                raise RuntimeError(
                    "Cannot create encrypted pre-migration snapshot: no DB or backup key file available."
                )
            snap_key_hex = primary_key_hex
        export_encrypted_db(conn, snap, snap_key_hex, preserve_user_version=True, verify=True)
        return snap

    export_plaintext_db(conn, snap)
    return snap


def maybe_snapshot_before_migration(
    conn: sqlite3.Connection,
    db_path: Optional[Union[str, Path]],
    users_existed: Optional[bool] = None,
) -> Optional[Path]:
    """Snapshot an existing, non-empty, file-backed DB that still needs migrations."""
    if get_user_version(conn) >= LATEST_VERSION:
        return None
    had_users = _table_exists(conn, "users") if users_existed is None else bool(users_existed)
    if not had_users or not _is_file_db(db_path):
        return None
    path = Path(str(db_path))
    try:
        non_empty = path.is_file() and path.stat().st_size > 0
    except OSError:
        non_empty = False
    if not non_empty:
        return None
    if conn.in_transaction:
        conn.commit()
    return create_pre_migration_snapshot(conn, path, LATEST_VERSION)


def run_migrations(
    conn: sqlite3.Connection,
    db_path: Optional[Union[str, Path]] = None,
    users_existed: Optional[bool] = None,
    snapshot: Optional[Union[str, Path]] = None,
) -> dict:
    """Apply all pending migrations in order. Idempotent; safe to call on every boot.

    `users_existed` reports whether the `users` table existed *before* base-schema
    creation (so a brand-new DB never gets a pointless snapshot); inferred when omitted.
    `snapshot` lets `init_db` pass a snapshot it already took before touching the schema.
    """
    current = get_user_version(conn)
    result = {"from_version": current, "to_version": current, "applied": [], "snapshot": None}
    if current >= LATEST_VERSION:
        return result

    if snapshot is not None:
        result["snapshot"] = str(snapshot)
    else:
        snap = maybe_snapshot_before_migration(conn, db_path, users_existed)
        result["snapshot"] = str(snap) if snap is not None else None

    if conn.in_transaction:
        conn.commit()
    prev_fk_row = conn.execute("PRAGMA foreign_keys").fetchone()
    prev_fk = int(prev_fk_row[0]) if prev_fk_row is not None else 1

    for version, fn in MIGRATIONS:
        if version <= current:
            continue
        if conn.in_transaction:
            conn.commit()
        if version in (3, 5, 6):
            # SQLite ignores PRAGMA foreign_keys changes inside a transaction.
            conn.execute("PRAGMA foreign_keys = OFF")
        try:
            conn.execute("BEGIN IMMEDIATE")
            try:
                fn(conn)
                if version in (3, 5, 6):
                    fk_violations = conn.execute("PRAGMA foreign_key_check").fetchall()
                    if fk_violations:
                        raise RuntimeError(
                            f"Foreign key check failed after migration v{version}: {[tuple(r) for r in fk_violations]}"
                        )
                _set_user_version(conn, version)
                conn.commit()
            except BaseException:
                conn.rollback()
                raise
        finally:
            if version in (3, 5, 6):
                conn.execute(f"PRAGMA foreign_keys = {1 if prev_fk else 0}")
        result["applied"].append(version)
        result["to_version"] = version
    return result
