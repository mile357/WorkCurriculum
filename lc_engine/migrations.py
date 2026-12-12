"""Ordered, `PRAGMA user_version`-driven SQLite schema migrations.

Each migration is a small idempotent function that runs inside one transaction and
bumps `PRAGMA user_version` on success. Before upgrading an existing, non-empty
file-backed database, an automatic consistent `.backup()` snapshot is written next
to the DB file (`<db>.pre-v<target>-<UTC timestamp>.bak`) so a failed or unwanted
upgrade can always be rolled back by hand.

Migrations never run destructive DML on every boot: anything that rewrites data
(e.g., the legacy duplicate-pending placement cleanup) runs exactly once here.
"""

from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable, List, Optional, Tuple, Union

LATEST_VERSION = 2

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
    """Baseline: ensure legacy v0 columns/tables exist + one-time pending-placement dedupe."""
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
    # (Previously ran on every boot inside init_db; now runs exactly once.)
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


MIGRATIONS: List[Tuple[int, Callable[[sqlite3.Connection], None]]] = [
    (1, _migration_v1),
    (2, _migration_v2),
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
    """Write a consistent online `.backup()` copy of the DB alongside the DB file."""
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")
    base = Path(str(db_path))
    snap = base.with_name(f"{base.name}.pre-v{int(target_version)}-{stamp}.bak")
    counter = 1
    while snap.exists():
        snap = base.with_name(f"{base.name}.pre-v{int(target_version)}-{stamp}-{counter}.bak")
        counter += 1
    dest = sqlite3.connect(str(snap))
    try:
        conn.backup(dest)
    finally:
        dest.close()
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
    for version, fn in MIGRATIONS:
        if version <= current:
            continue
        # Explicit BEGIN so DDL (ALTER/CREATE), DML, and the user_version bump are atomic.
        conn.execute("BEGIN IMMEDIATE")
        try:
            fn(conn)
            _set_user_version(conn, version)
            conn.commit()
        except BaseException:
            conn.rollback()
            raise
        result["applied"].append(version)
        result["to_version"] = version
    return result
