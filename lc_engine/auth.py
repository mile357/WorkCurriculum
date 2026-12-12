"""User authentication (Name + 4-digit PIN), PBKDF2 hashing, and session management."""

from __future__ import annotations

import hashlib
import hmac
import json
import math
import re
import secrets
import sqlite3
import threading
import time
from datetime import datetime, timedelta, timezone
from typing import Any, Callable, Dict, List, Optional, Tuple

from lc_engine.db import DB_LOCK, utc_now_iso

PIN_RE = re.compile(r"^\d{4}$")
HEX_COLOR_RE = re.compile(r"^#([0-9a-fA-F]{3}|[0-9a-fA-F]{6})$")
THEME_ID_RE = re.compile(r"^[a-zA-Z0-9_-]{1,64}$")

PBKDF2_ITERATIONS = 120_000
SESSION_COOKIE_NAME = "lc_session"
SESSION_TTL_DAYS = 30
VALID_ROLES = ("admin", "learner")
VALID_THEME_MODES = ("dark", "light")

# Escalating PIN brute-force protection: 5 errors -> 1 min, +1 min per 5 errors, capped at 10 min.
PIN_MAX_ATTEMPTS = 5
PIN_COOLDOWN_STEP_SECONDS = 60
PIN_COOLDOWN_MAX_STRIKES = 10
_PIN_CLOCK: Callable[[], float] = time.time


def reset_pin_rate_limits(conn: Optional[sqlite3.Connection] = None) -> None:
    """Clear persisted PIN rate-limit state (intended for tests)."""
    if conn is None:
        return
    with DB_LOCK:
        with conn:
            conn.execute("DELETE FROM pin_rate_limits")


class AppError(Exception):
    """Base error with HTTP status code."""

    status_code = 400


class ValidationError(AppError):
    status_code = 400


class AuthError(AppError):
    status_code = 401


class ForbiddenError(AppError):
    status_code = 403


class NotFoundError(AppError):
    status_code = 404


class ConflictError(AppError):
    status_code = 409


class UnsupportedMediaTypeError(AppError):
    status_code = 415


class RateLimitError(AppError):
    status_code = 429

    def __init__(self, message: str, retry_after: int = 60) -> None:
        super().__init__(message)
        self.retry_after = max(1, int(retry_after))


def _format_wait_duration(seconds: int) -> str:
    sec = max(1, int(seconds))
    if sec >= 60:
        mins = sec // 60
        rem = sec % 60
        if rem == 0:
            return f"{mins} minute" if mins == 1 else f"{mins} minutes"
        return f"{mins}m {rem}s"
    return f"{sec} second" if sec == 1 else f"{sec} seconds"


def _check_pin_rate_limit(conn: sqlite3.Connection, user_id: int) -> None:
    now = _PIN_CLOCK()
    with DB_LOCK:
        row = conn.execute(
            "SELECT locked_until FROM pin_rate_limits WHERE user_id = ?",
            (user_id,),
        ).fetchone()
    if row is None:
        return
    locked_until = float(row["locked_until"] or 0.0)
    if now < locked_until:
        max_wait = PIN_COOLDOWN_MAX_STRIKES * PIN_COOLDOWN_STEP_SECONDS
        remaining = min(max(1, int(math.ceil(locked_until - now))), max_wait)
        raise RateLimitError(
            f"Too many incorrect PIN tries. Please wait {_format_wait_duration(remaining)}.",
            retry_after=remaining,
        )


def _record_pin_failure(conn: sqlite3.Connection, user_id: int) -> None:
    now = _PIN_CLOCK()
    cooldown: Optional[int] = None
    with DB_LOCK:
        row = conn.execute(
            "SELECT failures, locked_until FROM pin_rate_limits WHERE user_id = ?",
            (user_id,),
        ).fetchone()
        failures = (int(row["failures"]) if row is not None else 0) + 1
        locked_until = float(row["locked_until"]) if row is not None else 0.0
        if failures % PIN_MAX_ATTEMPTS == 0:
            strikes = min(failures // PIN_MAX_ATTEMPTS, PIN_COOLDOWN_MAX_STRIKES)
            cooldown = strikes * PIN_COOLDOWN_STEP_SECONDS
            locked_until = now + cooldown
        with conn:
            conn.execute(
                """
                INSERT INTO pin_rate_limits (user_id, failures, locked_until)
                VALUES (?, ?, ?)
                ON CONFLICT(user_id) DO UPDATE SET
                    failures = excluded.failures,
                    locked_until = excluded.locked_until
                """,
                (user_id, failures, locked_until),
            )
    if cooldown is not None:
        raise RateLimitError(
            f"Too many incorrect PIN tries. Please wait {_format_wait_duration(cooldown)}.",
            retry_after=cooldown,
        )


def _record_pin_success(conn: sqlite3.Connection, user_id: int) -> None:
    with DB_LOCK:
        with conn:
            conn.execute("DELETE FROM pin_rate_limits WHERE user_id = ?", (user_id,))


def validate_name(name: Any) -> str:
    if not isinstance(name, str):
        raise ValidationError("Name must be a string.")
    cleaned = " ".join(name.strip().split())
    if not cleaned:
        raise ValidationError("Name is required.")
    if len(cleaned) > 64:
        raise ValidationError("Name must be 64 characters or fewer.")
    return cleaned


def validate_pin(pin: Any) -> str:
    if not isinstance(pin, str) or not PIN_RE.match(pin):
        raise ValidationError("PIN must be exactly 4 digits.")
    return pin


def validate_role(role: Any) -> str:
    if role not in VALID_ROLES:
        raise ValidationError("Role must be 'admin' or 'learner'.")
    return str(role)


def hash_pin(pin: str) -> Tuple[str, str]:
    """Hash a 4-digit PIN with PBKDF2-HMAC-SHA256. Must be called OUTSIDE DB_LOCK."""
    salt = secrets.token_bytes(16)
    digest = hashlib.pbkdf2_hmac("sha256", pin.encode("utf-8"), salt, PBKDF2_ITERATIONS)
    return digest.hex(), salt.hex()


def verify_pin(pin: str, pin_hash: str, pin_salt: str) -> bool:
    """Verify a 4-digit PIN against stored PBKDF2 hash. Must be called OUTSIDE DB_LOCK."""
    if not isinstance(pin, str) or not PIN_RE.match(pin):
        return False
    try:
        salt = bytes.fromhex(pin_salt)
    except ValueError:
        return False
    computed = hashlib.pbkdf2_hmac("sha256", pin.encode("utf-8"), salt, PBKDF2_ITERATIONS).hex()
    return hmac.compare_digest(computed, pin_hash)


def _hash_token(raw_token: str) -> str:
    return hashlib.sha256(raw_token.encode("utf-8")).hexdigest()


def _expires_iso(days: int = SESSION_TTL_DAYS) -> str:
    return (datetime.now(timezone.utc) + timedelta(days=days)).strftime("%Y-%m-%dT%H:%M:%SZ")


CANONICAL_THEME_ID = "atlas"
DEFAULT_ACCENT_COLOR = "#1F8A88"
LEGACY_RETIRED_THEMES = {
    "apollo",
    "apple",
    "beos",
    "bladerunner",
    "gameboy",
    "metro",
    "midcentury",
    "skyrim",
}


def _normalize_theme_id(raw: Optional[str]) -> str:
    tid = str(raw or "").strip()
    if not tid or tid in LEGACY_RETIRED_THEMES:
        return CANONICAL_THEME_ID
    return tid


def serialize_user(row: sqlite3.Row) -> Dict[str, Any]:
    theme_id = _normalize_theme_id(row["theme_id"])
    theme_mode = row["theme_mode"] or "dark"
    accent_color = row["accent_color"] or DEFAULT_ACCENT_COLOR
    return {
        "id": row["id"],
        "name": row["name"],
        "role": row["role"],
        "theme_id": theme_id,
        "theme_mode": theme_mode,
        "accent_color": accent_color,
        "themeId": theme_id,
        "theme": theme_mode,
        "accentColor": accent_color,
        "archived_at": row["archived_at"] if "archived_at" in row.keys() else None,
        "created_at": row["created_at"],
    }


def _create_session_locked(conn: sqlite3.Connection, user_id: int) -> str:
    raw_token = secrets.token_urlsafe(32)
    token_hash = _hash_token(raw_token)
    now = utc_now_iso()
    expires = _expires_iso()
    with conn:
        conn.execute("DELETE FROM sessions WHERE expires_at <= ?", (now,))
        conn.execute(
            "INSERT INTO sessions (token_hash, user_id, created_at, expires_at) VALUES (?, ?, ?, ?)",
            (token_hash, user_id, now, expires),
        )
    return raw_token


def get_bootstrap_status(
    conn: sqlite3.Connection,
    catalog: Optional[Dict[str, Any]] = None,
    badge_limit: int = 12,
) -> Dict[str, Any]:
    with DB_LOCK:
        rows = conn.execute(
            "SELECT id, name, role FROM users WHERE archived_at IS NULL ORDER BY CASE role WHEN 'admin' THEN 0 ELSE 1 END, name COLLATE NOCASE ASC"
        ).fetchall()

    recent_badges_fn = None
    if catalog is not None and len(rows) > 0:
        from lc_engine.ledger import get_learner_recent_badges

        recent_badges_fn = get_learner_recent_badges

    profiles: List[Dict[str, Any]] = []
    for r in rows:
        recent_badges: List[Dict[str, Any]] = []
        total_badge_count = 0
        if recent_badges_fn is not None:
            recent_badges, total_badge_count = recent_badges_fn(
                conn, r["id"], catalog, limit=badge_limit
            )
        profiles.append(
            {
                "id": r["id"],
                "name": r["name"],
                "role": r["role"],
                "recent_badges": recent_badges,
                "total_badge_count": total_badge_count,
            }
        )
    return {
        "needs_setup": len(profiles) == 0,
        "profiles": profiles,
        "custom_icons": catalog.get("icons", {}) if isinstance(catalog, dict) else {},
    }


def bootstrap_admin(conn: sqlite3.Connection, name: str, pin: str) -> Tuple[Dict[str, Any], str]:
    clean_name = validate_name(name)
    clean_pin = validate_pin(pin)
    pin_hash, pin_salt = hash_pin(clean_pin)
    now = utc_now_iso()

    with DB_LOCK:
        count = conn.execute("SELECT COUNT(*) FROM users").fetchone()[0]
        if count > 0:
            raise ConflictError("Initial admin setup has already been completed.")
        with conn:
            cur = conn.execute(
                """
                INSERT INTO users (name, role, pin_hash, pin_salt, created_at)
                VALUES (?, 'admin', ?, ?, ?)
                """,
                (clean_name, pin_hash, pin_salt, now),
            )
            user_id = cur.lastrowid
        row = conn.execute("SELECT * FROM users WHERE id = ?", (user_id,)).fetchone()
        token = _create_session_locked(conn, user_id)
    return serialize_user(row), token


def login_user(
    conn: sqlite3.Connection,
    user_id: Optional[int] = None,
    name: Optional[str] = None,
    pin: str = "",
) -> Tuple[Dict[str, Any], str]:
    if user_id is None and not (isinstance(name, str) and name.strip()):
        raise ValidationError("user_id or name is required.")
    if not isinstance(pin, str) or not pin:
        raise ValidationError("PIN is required.")

    with DB_LOCK:
        if user_id is not None:
            try:
                uid = int(user_id)
            except (TypeError, ValueError) as exc:
                raise ValidationError("Invalid user_id.") from exc
            row = conn.execute("SELECT * FROM users WHERE id = ?", (uid,)).fetchone()
        else:
            row = conn.execute(
                "SELECT * FROM users WHERE name = ? COLLATE NOCASE",
                (" ".join(name.strip().split()),),
            ).fetchone()

    if row is None or row["archived_at"] is not None:
        raise AuthError("Invalid profile or PIN.")

    _check_pin_rate_limit(conn, row["id"])
    if not verify_pin(pin, row["pin_hash"], row["pin_salt"]):
        _record_pin_failure(conn, row["id"])
        raise AuthError("Invalid profile or PIN.")
    _record_pin_success(conn, row["id"])

    with DB_LOCK:
        token = _create_session_locked(conn, row["id"])
    return serialize_user(row), token


def verify_user_pin(conn: sqlite3.Connection, user_id: int, pin: str) -> Dict[str, Any]:
    """Verify a user's 4-digit PIN without changing active login session."""
    try:
        uid = int(user_id)
    except (TypeError, ValueError) as exc:
        raise ValidationError("Invalid approver_id.") from exc

    if not isinstance(pin, str) or not pin:
        raise ValidationError("approver_pin is required.")

    with DB_LOCK:
        row = conn.execute("SELECT * FROM users WHERE id = ?", (uid,)).fetchone()
    if row is None or row["archived_at"] is not None:
        raise NotFoundError("Approver account not found.")

    _check_pin_rate_limit(conn, row["id"])
    if not verify_pin(pin, row["pin_hash"], row["pin_salt"]):
        _record_pin_failure(conn, row["id"])
        raise AuthError("Incorrect approver PIN.")
    _record_pin_success(conn, row["id"])

    return serialize_user(row)


def get_session_user(conn: sqlite3.Connection, raw_token: Optional[str]) -> Optional[Dict[str, Any]]:
    if not raw_token:
        return None
    token_hash = _hash_token(raw_token)
    now = utc_now_iso()
    with DB_LOCK:
        row = conn.execute(
            """
            SELECT u.*, s.expires_at
            FROM sessions s
            JOIN users u ON u.id = s.user_id
            WHERE s.token_hash = ?
            """,
            (token_hash,),
        ).fetchone()
        if row is None or row["archived_at"] is not None:
            return None
        if row["expires_at"] <= now:
            with conn:
                conn.execute("DELETE FROM sessions WHERE token_hash = ?", (token_hash,))
            return None
        return serialize_user(row)


def logout_session(conn: sqlite3.Connection, raw_token: Optional[str]) -> None:
    if not raw_token:
        return
    token_hash = _hash_token(raw_token)
    with DB_LOCK:
        with conn:
            conn.execute("DELETE FROM sessions WHERE token_hash = ?", (token_hash,))


def get_user_by_id(conn: sqlite3.Connection, user_id: int) -> Dict[str, Any]:
    with DB_LOCK:
        row = conn.execute("SELECT * FROM users WHERE id = ?", (user_id,)).fetchone()
    if row is None:
        raise NotFoundError("User not found.")
    return serialize_user(row)


def list_users_raw(conn: sqlite3.Connection) -> List[Dict[str, Any]]:
    with DB_LOCK:
        rows = conn.execute(
            "SELECT * FROM users ORDER BY CASE role WHEN 'admin' THEN 0 ELSE 1 END, name COLLATE NOCASE ASC"
        ).fetchall()
    return [serialize_user(r) for r in rows]


def update_user_preferences(
    conn: sqlite3.Connection,
    user_id: int,
    theme_id: Optional[str] = None,
    theme_mode: Optional[str] = None,
    accent_color: Optional[str] = None,
) -> Dict[str, Any]:
    updates: List[str] = []
    params: List[Any] = []

    if theme_id is not None:
        tid = str(theme_id).strip()
        if not THEME_ID_RE.match(tid):
            raise ValidationError("Invalid themeId.")
        updates.append("theme_id = ?")
        params.append(_normalize_theme_id(tid))

    if theme_mode is not None:
        mode = str(theme_mode).strip().lower()
        if mode not in VALID_THEME_MODES:
            raise ValidationError("Theme mode must be 'dark' or 'light'.")
        updates.append("theme_mode = ?")
        params.append(mode)

    if accent_color is not None:
        color = str(accent_color).strip()
        if not HEX_COLOR_RE.match(color):
            raise ValidationError("Accent color must be a valid hex color.")
        updates.append("accent_color = ?")
        params.append(color)

    with DB_LOCK:
        if updates:
            params.append(user_id)
            with conn:
                cur = conn.execute(
                    f"UPDATE users SET {', '.join(updates)} WHERE id = ?",
                    tuple(params),
                )
                if cur.rowcount == 0:
                    raise NotFoundError("User not found.")
        row = conn.execute("SELECT * FROM users WHERE id = ?", (user_id,)).fetchone()
        if row is None:
            raise NotFoundError("User not found.")
    return serialize_user(row)


def create_user(conn: sqlite3.Connection, name: str, role: str, pin: str) -> Dict[str, Any]:
    clean_name = validate_name(name)
    clean_role = validate_role(role)
    clean_pin = validate_pin(pin)
    pin_hash, pin_salt = hash_pin(clean_pin)
    now = utc_now_iso()

    initial_celebrations = (
        json.dumps(
            {
                "initialized": True,
                "fresh_learner": True,
                "home_seen_badge_keys": [],
                "home_seen_mentor": False,
                "map_seen_badge_keys": [],
                "map_seen_unlocked_skills": None,
                "map_seen_unlocked_domains": None,
            }
        )
        if clean_role == "learner"
        else None
    )

    with DB_LOCK:
        try:
            with conn:
                cur = conn.execute(
                    """
                    INSERT INTO users (name, role, pin_hash, pin_salt, celebrations_json, created_at)
                    VALUES (?, ?, ?, ?, ?, ?)
                    """,
                    (clean_name, clean_role, pin_hash, pin_salt, initial_celebrations, now),
                )
                uid = cur.lastrowid
        except sqlite3.IntegrityError as exc:
            raise ConflictError("A user with that name already exists.") from exc
        row = conn.execute("SELECT * FROM users WHERE id = ?", (uid,)).fetchone()
    return serialize_user(row)


def update_user(
    conn: sqlite3.Connection,
    target_user_id: int,
    name: Optional[str] = None,
    role: Optional[str] = None,
    pin: Optional[str] = None,
) -> Dict[str, Any]:
    updates: List[str] = []
    params: List[Any] = []

    if name is not None:
        updates.append("name = ?")
        params.append(validate_name(name))

    clean_role: Optional[str] = None
    if role is not None:
        clean_role = validate_role(role)
        updates.append("role = ?")
        params.append(clean_role)

    if pin is not None and pin != "":
        clean_pin = validate_pin(pin)
        pin_hash, pin_salt = hash_pin(clean_pin)
        updates.append("pin_hash = ?")
        params.append(pin_hash)
        updates.append("pin_salt = ?")
        params.append(pin_salt)

    with DB_LOCK:
        existing = conn.execute("SELECT * FROM users WHERE id = ?", (target_user_id,)).fetchone()
        if existing is None:
            raise NotFoundError("User not found.")

        if (
            clean_role is not None
            and existing["role"] == "admin"
            and existing["archived_at"] is None
            and clean_role != "admin"
        ):
            admin_count = conn.execute(
                "SELECT COUNT(*) FROM users WHERE role = 'admin' AND archived_at IS NULL"
            ).fetchone()[0]
            if admin_count <= 1:
                raise ConflictError("Cannot demote the last remaining admin.")

        pin_changed = pin is not None and pin != ""
        if updates:
            invalidate_sessions = pin_changed or (
                clean_role is not None and existing["role"] == "admin" and clean_role != "admin"
            )
            params.append(target_user_id)
            try:
                with conn:
                    conn.execute(
                        f"UPDATE users SET {', '.join(updates)} WHERE id = ?",
                        tuple(params),
                    )
                    if invalidate_sessions:
                        conn.execute("DELETE FROM sessions WHERE user_id = ?", (target_user_id,))
                    if pin_changed:
                        conn.execute("DELETE FROM pin_rate_limits WHERE user_id = ?", (target_user_id,))
            except sqlite3.IntegrityError as exc:
                raise ConflictError("A user with that name already exists.") from exc

        row = conn.execute("SELECT * FROM users WHERE id = ?", (target_user_id,)).fetchone()
    return serialize_user(row)


def delete_user(conn: sqlite3.Connection, target_user_id: int, acting_admin_id: int) -> Dict[str, Any]:
    """Soft-archive a user (preserving all historical endorsements/audit records forever)."""
    if target_user_id == acting_admin_id:
        raise ConflictError("Cannot archive your own active admin account.")

    with DB_LOCK:
        existing = conn.execute("SELECT * FROM users WHERE id = ?", (target_user_id,)).fetchone()
        if existing is None:
            raise NotFoundError("User not found.")

        if existing["role"] == "admin" and existing["archived_at"] is None:
            admin_count = conn.execute(
                "SELECT COUNT(*) FROM users WHERE role = 'admin' AND archived_at IS NULL"
            ).fetchone()[0]
            if admin_count <= 1:
                raise ConflictError("Cannot archive the last remaining active Guide.")

        now = utc_now_iso()
        with conn:
            conn.execute(
                "UPDATE users SET archived_at = ? WHERE id = ?",
                (now, target_user_id),
            )
            conn.execute("DELETE FROM sessions WHERE user_id = ?", (target_user_id,))
            conn.execute("DELETE FROM pin_rate_limits WHERE user_id = ?", (target_user_id,))
        row = conn.execute("SELECT * FROM users WHERE id = ?", (target_user_id,)).fetchone()
    return serialize_user(row)


def restore_user(conn: sqlite3.Connection, target_user_id: int) -> Dict[str, Any]:
    """Restore a previously archived user back to active status."""
    with DB_LOCK:
        existing = conn.execute("SELECT * FROM users WHERE id = ?", (target_user_id,)).fetchone()
        if existing is None:
            raise NotFoundError("User not found.")
        with conn:
            conn.execute(
                "UPDATE users SET archived_at = NULL WHERE id = ?",
                (target_user_id,),
            )
        row = conn.execute("SELECT * FROM users WHERE id = ?", (target_user_id,)).fetchone()
    return serialize_user(row)
