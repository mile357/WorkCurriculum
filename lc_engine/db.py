"""SQLite database initialization, WAL configuration, and concurrency lock."""

from __future__ import annotations

import os
import sqlite3
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional, Union

from lc_engine.crypto import (
    DB_DATABASE_ERRORS,
    DB_ERRORS,
    DB_INTEGRITY_ERRORS,
    DB_OPERATIONAL_ERRORS,
    DEFAULT_DB_KEY_FILE,
    is_connection_encrypted,
    is_encryption_required,
    load_raw_key_hex,
    open_sqlcipher_connection,
    refuse_env_keys,
)

DB_LOCK = threading.RLock()

ROOT_DIR = Path(__file__).resolve().parent.parent
DEFAULT_DB_PATH = ROOT_DIR / "data" / "workcurriculum.db"
# Pre-fork LifeCurriculum default; reused automatically when it exists and the new file does not.
LEGACY_DEFAULT_DB_PATH = ROOT_DIR / "data" / "lifecurriculum.db"

SCHEMA_STATEMENTS = [
    """
    CREATE TABLE IF NOT EXISTS users (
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
    """,
    """
    CREATE TABLE IF NOT EXISTS user_identities (
      provider TEXT NOT NULL CHECK(provider IN ('entra', 'google', 'oidc', 'local')),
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
      totp_pending_secret TEXT,
      totp_enabled_at TEXT,
      totp_last_step INTEGER,
      recovery_codes_json TEXT,
      must_change INTEGER NOT NULL DEFAULT 0,
      updated_at TEXT NOT NULL
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS sessions (
      token_hash TEXT PRIMARY KEY,
      user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
      auth_method TEXT NOT NULL DEFAULT 'local',
      created_at TEXT NOT NULL,
      last_seen_at TEXT NOT NULL,
      idle_expires_at TEXT NOT NULL,
      expires_at TEXT NOT NULL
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
      provider TEXT NOT NULL DEFAULT 'entra',
      nonce TEXT NOT NULL,
      code_verifier TEXT NOT NULL,
      browser_binding_hash TEXT NOT NULL DEFAULT '',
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
    CREATE TABLE IF NOT EXISTS revocation_batches (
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
    """,
    """
    CREATE TABLE IF NOT EXISTS endorsements (
      id INTEGER PRIMARY KEY AUTOINCREMENT,
      learner_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
      skill_id TEXT NOT NULL,
      level_x2 INTEGER NOT NULL CHECK(level_x2 BETWEEN 1 AND 8),
      approver_id INTEGER REFERENCES users(id) ON DELETE SET NULL,
      approver_authority TEXT NOT NULL CHECK(approver_authority IN ('guide', 'line', 'peer')),
      created_at TEXT NOT NULL,
      revoked_by_batch_id INTEGER REFERENCES revocation_batches(id),
      skill_hash TEXT DEFAULT NULL,
      purged_approver_token TEXT DEFAULT NULL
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
    """
    CREATE TABLE IF NOT EXISTS active_skills (
      user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
      skill_id TEXT NOT NULL,
      pinned_at TEXT NOT NULL,
      PRIMARY KEY (user_id, skill_id)
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS placement_submissions (
      id INTEGER PRIMARY KEY AUTOINCREMENT,
      learner_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
      domain_id TEXT NOT NULL,
      proposals_json TEXT NOT NULL,
      status TEXT NOT NULL CHECK(status IN ('pending', 'reviewed')),
      created_at TEXT NOT NULL,
      reviewed_by_admin_id INTEGER REFERENCES users(id) ON DELETE SET NULL,
      reviewed_at TEXT
    )
    """,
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
    """,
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
    """,
    """
    CREATE TABLE IF NOT EXISTS pack_settings (
      pack_id TEXT PRIMARY KEY,
      disabled INTEGER NOT NULL DEFAULT 0,
      updated_at TEXT NOT NULL
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS user_tree_preferences (
      user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
      tree_id TEXT NOT NULL,
      visible INTEGER NOT NULL CHECK(visible IN (0, 1)),
      updated_at TEXT NOT NULL,
      PRIMARY KEY (user_id, tree_id)
    )
    """,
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
    "CREATE INDEX IF NOT EXISTS idx_users_manager ON users(manager_id)",
    "CREATE INDEX IF NOT EXISTS idx_users_email ON users(email)",
    "CREATE UNIQUE INDEX IF NOT EXISTS idx_users_email_unique ON users(lower(email)) WHERE email IS NOT NULL",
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
    "CREATE INDEX IF NOT EXISTS idx_db_packs_owner ON db_packs(owner_user_id)",
    "CREATE INDEX IF NOT EXISTS idx_db_packs_scope ON db_packs(scope)",
    "CREATE INDEX IF NOT EXISTS idx_db_pack_entities_pack ON db_pack_entities(pack_id)",
    "CREATE INDEX IF NOT EXISTS idx_curriculum_assignments_pack ON curriculum_assignments(pack_id)",
    "CREATE INDEX IF NOT EXISTS idx_curriculum_assignments_target_user ON curriculum_assignments(target_user_id)",
]


def utc_now_iso() -> str:
    """Return current UTC timestamp in sortable ISO-8601 format."""
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def get_db_path() -> Path:
    """Return configured SQLite path: WC_DB_PATH > legacy LC_DB_PATH > data/workcurriculum.db.

    Falls back to an existing pre-fork `data/lifecurriculum.db` when `workcurriculum.db`
    does not exist yet, so upgrading a direct-run install never strands its data.
    """
    for env_name in ("WC_DB_PATH", "LC_DB_PATH"):
        env_path = os.environ.get(env_name, "").strip()
        if env_path:
            return Path(env_path)
    if not DEFAULT_DB_PATH.exists() and LEGACY_DEFAULT_DB_PATH.is_file():
        return LEGACY_DEFAULT_DB_PATH
    return DEFAULT_DB_PATH


def _main_db_file(conn: Any) -> Optional[str]:
    """Return the on-disk path of the connection's main database ('' / None for memory)."""
    try:
        for row in conn.execute("PRAGMA database_list").fetchall():
            if row[1] == "main":
                return row[2] or None
    except DB_ERRORS:
        return None
    return None


class _WCPlainConnection(sqlite3.Connection):
    """Plain SQLite connection carrying collision-free cache identity and close cleanup."""

    _wc_db_key: Optional[str] = None

    def close(self) -> None:
        try:
            from lc_engine import perf_cache

            perf_cache.evict_connection(self)
        except Exception:
            pass
        super().close()


def get_connection(
    db_path: Optional[Union[str, Path]] = None,
    *,
    key_file: Optional[Union[str, Path]] = None,
    require_encryption: Optional[bool] = None,
) -> Any:
    """Open a SQLite or SQLCipher connection configured with WAL mode, temp_store=MEMORY, and FKs."""
    refuse_env_keys()
    path_str = str(db_path) if db_path is not None else str(get_db_path())
    req_enc = is_encryption_required() if require_encryption is None else bool(require_encryption)

    resolved_key_file: Optional[Path] = None
    if key_file is not None and str(key_file).strip():
        resolved_key_file = Path(str(key_file).strip())
    else:
        env_key_file = os.environ.get("WC_DB_KEY_FILE", "").strip()
        if env_key_file:
            resolved_key_file = Path(env_key_file)
        elif req_enc:
            resolved_key_file = DEFAULT_DB_KEY_FILE

    if req_enc or resolved_key_file is not None:
        if resolved_key_file is None:
            resolved_key_file = DEFAULT_DB_KEY_FILE
        key_hex = load_raw_key_hex(resolved_key_file, db_path=path_str, label="DB key")
        return open_sqlcipher_connection(path_str, key_hex, key_file=resolved_key_file)

    if path_str != ":memory:" and not path_str.startswith("file:"):
        Path(path_str).parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(
        path_str,
        check_same_thread=False,
        timeout=30.0,
        factory=_WCPlainConnection,
    )
    conn.row_factory = sqlite3.Row
    try:
        from lc_engine import perf_cache

        conn._wc_db_key = perf_cache.compute_db_key(path_str)
    except Exception:
        pass
    conn.execute("PRAGMA temp_store = MEMORY;")
    conn.execute("PRAGMA foreign_keys = ON;")
    conn.execute("PRAGMA journal_mode = WAL;")
    conn.execute("PRAGMA synchronous = NORMAL;")
    conn.execute("PRAGMA busy_timeout = 5000;")
    return conn


def init_db(
    conn: Optional[Any] = None,
    db_path: Optional[Union[str, Path]] = None,
    *,
    key_file: Optional[Union[str, Path]] = None,
    require_encryption: Optional[bool] = None,
) -> Any:
    """Create latest base schema on fresh DBs, or apply ordered migrations on existing DBs."""
    from lc_engine.migrations import LATEST_VERSION, maybe_snapshot_before_migration, run_migrations

    target = (
        conn
        if conn is not None
        else get_connection(db_path, key_file=key_file, require_encryption=require_encryption)
    )
    with DB_LOCK:
        file_path = _main_db_file(target)
        users_existed = (
            target.execute(
                "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'users'"
            ).fetchone()
            is not None
        )
        if not users_existed:
            with target:
                for stmt in SCHEMA_STATEMENTS:
                    target.execute(stmt)
                target.execute(f"PRAGMA user_version = {int(LATEST_VERSION)}")
            try:
                from lc_engine import perf_cache

                perf_cache.bump_org(target)
                perf_cache.bump_endorsements(target)
            except Exception:
                pass
            return target

        snapshot = maybe_snapshot_before_migration(target, file_path, users_existed)
        run_migrations(
            target,
            db_path=file_path,
            users_existed=users_existed,
            snapshot=snapshot,
        )
    try:
        from lc_engine import perf_cache

        perf_cache.bump_org(target)
        perf_cache.bump_endorsements(target)
    except Exception:
        pass
    return target
