"""Session management: rotated hashed tokens, idle & absolute timeouts, MFA challenges."""

from __future__ import annotations

import hashlib
import os
import secrets
import sqlite3
import time
from datetime import datetime, timedelta, timezone
from typing import Any, Callable, Dict, Optional

from lc_engine.db import DB_LOCK

SESSION_COOKIE_NAME_HTTPS = "__Host-wc_session"
SESSION_COOKIE_NAME_DEV = "wc_session"

DEFAULT_IDLE_MINUTES = 60
DEFAULT_ABSOLUTE_HOURS = 12

_CLOCK: Callable[[], float] = time.time


def get_session_idle_minutes() -> int:
    raw = os.environ.get("WC_SESSION_IDLE_MINUTES", "").strip()
    if not raw:
        return DEFAULT_IDLE_MINUTES
    try:
        return max(1, int(raw))
    except ValueError:
        return DEFAULT_IDLE_MINUTES


def get_session_absolute_hours() -> int:
    raw = os.environ.get("WC_SESSION_ABSOLUTE_HOURS", "").strip()
    if not raw:
        return DEFAULT_ABSOLUTE_HOURS
    try:
        return max(1, int(raw))
    except ValueError:
        return DEFAULT_ABSOLUTE_HOURS


def hash_token(raw_token: str) -> str:
    return hashlib.sha256(raw_token.encode("utf-8")).hexdigest()


def _ts_to_iso(ts: float) -> str:
    return datetime.fromtimestamp(ts, tz=timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def create_session(conn: sqlite3.Connection, user_id: int, auth_method: str = "local") -> str:
    raw_token = secrets.token_urlsafe(32)
    token_hash = hash_token(raw_token)
    now_ts = _CLOCK()
    now_iso = _ts_to_iso(now_ts)
    abs_exp_ts = now_ts + get_session_absolute_hours() * 3600
    idle_exp_ts = min(abs_exp_ts, now_ts + get_session_idle_minutes() * 60)
    abs_iso = _ts_to_iso(abs_exp_ts)
    idle_iso = _ts_to_iso(idle_exp_ts)

    with DB_LOCK:
        with conn:
            conn.execute(
                "DELETE FROM sessions WHERE expires_at <= ? OR idle_expires_at <= ?",
                (now_iso, now_iso),
            )
            conn.execute(
                """
                INSERT INTO sessions (token_hash, user_id, auth_method, created_at, last_seen_at, idle_expires_at, expires_at)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (token_hash, user_id, str(auth_method or "local"), now_iso, now_iso, idle_iso, abs_iso),
            )
    return raw_token


def get_session_user(conn: sqlite3.Connection, raw_token: Optional[str]) -> Optional[Dict[str, Any]]:
    from lc_engine.org import serialize_user

    if not raw_token:
        return None
    token_hash = hash_token(raw_token)
    now_ts = _CLOCK()
    now_iso = _ts_to_iso(now_ts)

    with DB_LOCK:
        row = conn.execute(
            """
            SELECT u.*,
                   s.auth_method AS session_auth_method,
                   s.idle_expires_at,
                   s.expires_at,
                   EXISTS(SELECT 1 FROM local_credentials lc WHERE lc.user_id = u.id) AS has_local_credentials,
                   EXISTS(SELECT 1 FROM local_credentials lc WHERE lc.user_id = u.id AND lc.totp_enabled_at IS NOT NULL) AS totp_enabled,
                   COALESCE((SELECT lc.must_change FROM local_credentials lc WHERE lc.user_id = u.id), 0) AS must_change_password,
                   EXISTS(SELECT 1 FROM user_identities ui WHERE ui.user_id = u.id AND ui.provider = 'entra') AS entra_linked,
                   EXISTS(SELECT 1 FROM user_identities ui WHERE ui.user_id = u.id AND ui.provider != 'local') AS sso_linked,
                   EXISTS(SELECT 1 FROM users r WHERE r.manager_id = u.id AND r.archived_at IS NULL) AS has_reports
            FROM sessions s
            JOIN users u ON u.id = s.user_id
            WHERE s.token_hash = ?
            """,
            (token_hash,),
        ).fetchone()
        if row is None or row["archived_at"] is not None:
            return None
        if row["expires_at"] <= now_iso or row["idle_expires_at"] <= now_iso:
            with conn:
                conn.execute("DELETE FROM sessions WHERE token_hash = ?", (token_hash,))
            return None

        # Refresh sliding idle timeout (capped at absolute expires_at)
        new_idle_iso = _ts_to_iso(now_ts + get_session_idle_minutes() * 60)
        if new_idle_iso > row["expires_at"]:
            new_idle_iso = row["expires_at"]
        with conn:
            conn.execute(
                "UPDATE sessions SET last_seen_at = ?, idle_expires_at = ? WHERE token_hash = ?",
                (now_iso, new_idle_iso, token_hash),
            )
    user = serialize_user(row)
    user["auth_method"] = row["session_auth_method"]
    user["must_change_password"] = bool(row["must_change_password"])
    return user


def revoke_session(conn: sqlite3.Connection, raw_token: Optional[str]) -> None:
    if not raw_token:
        return
    token_hash = hash_token(raw_token)
    with DB_LOCK:
        with conn:
            conn.execute("DELETE FROM sessions WHERE token_hash = ?", (token_hash,))


def revoke_all_user_sessions(
    conn: sqlite3.Connection, user_id: int, except_token: Optional[str] = None
) -> int:
    with DB_LOCK:
        with conn:
            conn.execute("DELETE FROM mfa_challenges WHERE user_id = ?", (user_id,))
            if except_token:
                cur = conn.execute(
                    "DELETE FROM sessions WHERE user_id = ? AND token_hash != ?",
                    (user_id, hash_token(except_token)),
                )
            else:
                cur = conn.execute("DELETE FROM sessions WHERE user_id = ?", (user_id,))
            return int(cur.rowcount or 0)


def create_mfa_challenge(conn: sqlite3.Connection, user_id: int, ttl_seconds: int = 300) -> str:
    raw = secrets.token_urlsafe(32)
    now_ts = _CLOCK()
    with DB_LOCK:
        with conn:
            conn.execute("DELETE FROM mfa_challenges WHERE expires_at <= ?", (now_ts,))
            conn.execute(
                """
                INSERT INTO mfa_challenges (token_hash, user_id, created_at, expires_at)
                VALUES (?, ?, ?, ?)
                """,
                (hash_token(raw), user_id, now_ts, now_ts + ttl_seconds),
            )
    return raw


def peek_mfa_challenge(conn: sqlite3.Connection, raw_token: str) -> Optional[int]:
    now_ts = _CLOCK()
    th = hash_token(raw_token)
    with DB_LOCK:
        row = conn.execute(
            "SELECT user_id, expires_at FROM mfa_challenges WHERE token_hash = ?",
            (th,),
        ).fetchone()
        if row is None:
            return None
        if float(row["expires_at"]) <= now_ts:
            with conn:
                conn.execute("DELETE FROM mfa_challenges WHERE token_hash = ?", (th,))
            return None
        return int(row["user_id"])


def consume_mfa_challenge(conn: sqlite3.Connection, raw_token: str) -> bool:
    now_ts = _CLOCK()
    th = hash_token(raw_token)
    with DB_LOCK:
        with conn:
            cur = conn.execute(
                "DELETE FROM mfa_challenges WHERE token_hash = ? AND expires_at > ?",
                (th, now_ts),
            )
            return int(cur.rowcount or 0) > 0
