"""SQLite database initialization, WAL configuration, and concurrency lock."""

from __future__ import annotations

import os
import sqlite3
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional, Union

DB_LOCK = threading.RLock()

ROOT_DIR = Path(__file__).resolve().parent.parent
DEFAULT_DB_PATH = ROOT_DIR / "data" / "workcurriculum.db"
# Pre-fork LifeCurriculum default; reused automatically when it exists and the new file does not.
LEGACY_DEFAULT_DB_PATH = ROOT_DIR / "data" / "lifecurriculum.db"

SCHEMA_STATEMENTS = [
    """
    CREATE TABLE IF NOT EXISTS users (
      id INTEGER PRIMARY KEY AUTOINCREMENT,
      name TEXT NOT NULL UNIQUE COLLATE NOCASE,
      role TEXT NOT NULL CHECK(role IN ('admin', 'learner')),
      pin_hash TEXT NOT NULL,
      pin_salt TEXT NOT NULL,
      theme_id TEXT DEFAULT 'atlas',
      theme_mode TEXT DEFAULT 'dark',
      accent_color TEXT DEFAULT '#1F8A88',
      celebrations_json TEXT DEFAULT NULL,
      archived_at TEXT DEFAULT NULL,
      created_at TEXT NOT NULL
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS sessions (
      token_hash TEXT PRIMARY KEY,
      user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
      created_at TEXT NOT NULL,
      expires_at TEXT NOT NULL
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS pin_rate_limits (
      user_id INTEGER PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE,
      failures INTEGER NOT NULL DEFAULT 0,
      locked_until REAL NOT NULL DEFAULT 0
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS revocation_batches (
      id INTEGER PRIMARY KEY AUTOINCREMENT,
      mode TEXT NOT NULL CHECK(mode IN ('single', 'pair')),
      target_approver_a INTEGER NOT NULL REFERENCES users(id),
      target_approver_b INTEGER REFERENCES users(id),
      skill_id TEXT,
      since_ts TEXT,
      until_ts TEXT,
      reason TEXT NOT NULL DEFAULT '',
      created_by_admin_id INTEGER NOT NULL REFERENCES users(id),
      created_at TEXT NOT NULL,
      undone_at TEXT,
      undone_by_admin_id INTEGER REFERENCES users(id)
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS endorsements (
      id INTEGER PRIMARY KEY AUTOINCREMENT,
      learner_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
      skill_id TEXT NOT NULL,
      level_x2 INTEGER NOT NULL CHECK(level_x2 BETWEEN 1 AND 8),
      approver_id INTEGER NOT NULL REFERENCES users(id),
      approver_was_admin INTEGER NOT NULL CHECK(approver_was_admin IN (0, 1)),
      created_at TEXT NOT NULL,
      revoked_by_batch_id INTEGER REFERENCES revocation_batches(id)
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
      reviewed_by_admin_id INTEGER REFERENCES users(id),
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
    "CREATE INDEX IF NOT EXISTS idx_sessions_user_id ON sessions(user_id)",
    "CREATE INDEX IF NOT EXISTS idx_sessions_expires_at ON sessions(expires_at)",
    "CREATE INDEX IF NOT EXISTS idx_endorsements_learner_skill ON endorsements(learner_id, skill_id)",
    "CREATE INDEX IF NOT EXISTS idx_endorsements_approver ON endorsements(approver_id)",
    "CREATE INDEX IF NOT EXISTS idx_endorsements_batch ON endorsements(revoked_by_batch_id)",
    "CREATE INDEX IF NOT EXISTS idx_endorsements_skill ON endorsements(skill_id)",
    "CREATE INDEX IF NOT EXISTS idx_placements_status ON placement_submissions(status, created_at)",
    "CREATE INDEX IF NOT EXISTS idx_placements_learner ON placement_submissions(learner_id)",
    "CREATE INDEX IF NOT EXISTS idx_user_tree_prefs_user ON user_tree_preferences(user_id)",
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


def _main_db_file(conn: sqlite3.Connection) -> Optional[str]:
    """Return the on-disk path of the connection's main database ('' / None for memory)."""
    try:
        for row in conn.execute("PRAGMA database_list").fetchall():
            if row[1] == "main":
                return row[2] or None
    except sqlite3.Error:
        return None
    return None


def get_connection(db_path: Optional[Union[str, Path]] = None) -> sqlite3.Connection:
    """Open a SQLite connection configured with WAL mode and foreign keys."""
    path_str = str(db_path) if db_path is not None else str(get_db_path())
    if path_str != ":memory:" and not path_str.startswith("file:"):
        Path(path_str).parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path_str, check_same_thread=False, timeout=30.0)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON;")
    conn.execute("PRAGMA journal_mode = WAL;")
    conn.execute("PRAGMA synchronous = NORMAL;")
    conn.execute("PRAGMA busy_timeout = 5000;")
    return conn


def init_db(
    conn: Optional[sqlite3.Connection] = None,
    db_path: Optional[Union[str, Path]] = None,
) -> sqlite3.Connection:
    """Create base tables if absent, then apply ordered migrations (lc_engine/migrations.py).

    No destructive DML runs here on every boot: one-time data fixes live in numbered
    migrations, and an existing non-empty DB is snapshotted before it is upgraded.
    """
    from lc_engine.migrations import maybe_snapshot_before_migration, run_migrations

    target = conn if conn is not None else get_connection(db_path)
    with DB_LOCK:
        file_path = _main_db_file(target)
        users_existed = (
            target.execute(
                "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'users'"
            ).fetchone()
            is not None
        )
        snapshot = maybe_snapshot_before_migration(target, file_path, users_existed)
        with target:
            for stmt in SCHEMA_STATEMENTS:
                target.execute(stmt)
        run_migrations(
            target,
            db_path=file_path,
            users_existed=users_existed,
            snapshot=snapshot,
        )
    return target
