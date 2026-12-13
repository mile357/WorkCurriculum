"""Workplace org hierarchy, user CRUD, cycle-safe reporting chains, visibility grants, CSV import, and purge."""

from __future__ import annotations

import csv
import io
import json
import re
import secrets
import sqlite3
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional, Set, Tuple

from lc_engine import perf_cache
from lc_engine.audit_log import record_security_event
from lc_engine.db import DB_INTEGRITY_ERRORS, DB_LOCK, utc_now_iso
from lc_engine.errors import ConflictError, ForbiddenError, NotFoundError, ValidationError

HEX_COLOR_RE = re.compile(r"^#([0-9a-fA-F]{3}|[0-9a-fA-F]{6})$")
THEME_ID_RE = re.compile(r"^[a-zA-Z0-9_-]{1,64}$")
EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")

CANONICAL_THEME_ID = "atlas"
DEFAULT_ACCENT_COLOR = "#1F8A88"
VALID_THEME_MODES = ("dark", "light")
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

_UNSET = object()


def _initial_celebrations_json() -> str:
    return json.dumps(
        {
            "initialized": True,
            "fresh_learner": True,
            "home_seen_badge_keys": [],
            "home_seen_mentor": False,
            "map_seen_badge_keys": [],
            "map_seen_unlocked_skills": None,
            "map_seen_unlocked_domains": None,
        },
        separators=(",", ":"),
    )


def _normalize_theme_id(raw: Optional[str]) -> str:
    tid = str(raw or "").strip()
    if not tid or tid in LEGACY_RETIRED_THEMES:
        return CANONICAL_THEME_ID
    return tid


def validate_display_name(name: Any) -> str:
    if not isinstance(name, str):
        raise ValidationError("Display name must be a string.")
    cleaned = " ".join(name.strip().split())
    if not cleaned:
        raise ValidationError("Display name is required.")
    if len(cleaned) > 64:
        raise ValidationError("Display name must be 64 characters or fewer.")
    return cleaned


def validate_email(email: Any) -> Optional[str]:
    if email is None:
        return None
    if not isinstance(email, str):
        raise ValidationError("Email must be a string.")
    cleaned = email.strip().lower()
    if not cleaned:
        return None
    if len(cleaned) > 254 or not EMAIL_RE.match(cleaned):
        raise ValidationError("Invalid email address.")
    return cleaned


def validate_job_title(title: Any) -> str:
    if title is None:
        return ""
    if not isinstance(title, str):
        raise ValidationError("Job title must be a string.")
    cleaned = " ".join(title.strip().split())
    if len(cleaned) > 80:
        raise ValidationError("Job title must be 80 characters or fewer.")
    return cleaned


def _parse_bool_flag(val: Any, default: bool = False) -> bool:
    if val is None:
        return default
    if isinstance(val, bool):
        return val
    if isinstance(val, int):
        return bool(val)
    if isinstance(val, str):
        s = val.strip().lower()
        if s in ("1", "true", "yes", "on"):
            return True
        if s in ("0", "false", "no", "off", ""):
            return False
    raise ValidationError("Boolean flag must be true or false.")


def serialize_user(row: sqlite3.Row) -> Dict[str, Any]:
    keys = set(row.keys())
    display_name = row["display_name"]
    theme_id = _normalize_theme_id(row["theme_id"])
    theme_mode = row["theme_mode"] or "dark"
    accent_color = row["accent_color"] or DEFAULT_ACCENT_COLOR
    return {
        "id": row["id"],
        "display_name": display_name,
        "name": display_name,
        "email": row["email"],
        "job_title": row["job_title"] or "",
        "manager_id": row["manager_id"],
        "is_super_admin": bool(row["is_super_admin"]),
        "can_author_curricula": bool(row["can_author_curricula"]),
        "mentor_listing_opt_in": bool(row["mentor_listing_opt_in"]),
        "has_reports": bool(row["has_reports"]) if "has_reports" in keys else False,
        "has_local_credentials": bool(row["has_local_credentials"]) if "has_local_credentials" in keys else False,
        "totp_enabled": bool(row["totp_enabled"]) if "totp_enabled" in keys else False,
        "must_change_password": bool(row["must_change_password"]) if "must_change_password" in keys else False,
        "entra_linked": bool(row["entra_linked"]) if "entra_linked" in keys else False,
        "sso_linked": bool(row["sso_linked"])
        if "sso_linked" in keys
        else (bool(row["entra_linked"]) if "entra_linked" in keys else False),
        "theme_id": theme_id,
        "theme_mode": theme_mode,
        "accent_color": accent_color,
        "themeId": theme_id,
        "theme": theme_mode,
        "accentColor": accent_color,
        "archived_at": row["archived_at"],
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
    }


_USER_SELECT = """
SELECT u.*,
       EXISTS(SELECT 1 FROM local_credentials lc WHERE lc.user_id = u.id) AS has_local_credentials,
       EXISTS(SELECT 1 FROM local_credentials lc WHERE lc.user_id = u.id AND lc.totp_enabled_at IS NOT NULL) AS totp_enabled,
       COALESCE((SELECT lc.must_change FROM local_credentials lc WHERE lc.user_id = u.id), 0) AS must_change_password,
       EXISTS(SELECT 1 FROM user_identities ui WHERE ui.user_id = u.id AND ui.provider = 'entra') AS entra_linked,
       EXISTS(SELECT 1 FROM user_identities ui WHERE ui.user_id = u.id AND ui.provider != 'local') AS sso_linked,
       EXISTS(SELECT 1 FROM users r WHERE r.manager_id = u.id AND r.archived_at IS NULL) AS has_reports
FROM users u
"""


def get_user_by_id(conn: sqlite3.Connection, user_id: int) -> Dict[str, Any]:
    with DB_LOCK:
        row = conn.execute(f"{_USER_SELECT} WHERE u.id = ?", (int(user_id),)).fetchone()
    if row is None:
        raise NotFoundError("User not found.")
    return serialize_user(row)


def list_users_raw(conn: sqlite3.Connection, include_archived: bool = True) -> List[Dict[str, Any]]:
    where = "" if include_archived else "WHERE u.archived_at IS NULL"
    with DB_LOCK:
        rows = conn.execute(
            f"""
            {_USER_SELECT}
            {where}
            ORDER BY u.is_super_admin DESC, u.display_name COLLATE NOCASE ASC, u.id ASC
            """
        ).fetchall()
    return [serialize_user(r) for r in rows]


def get_direct_reports(conn: sqlite3.Connection, manager_id: int) -> List[Dict[str, Any]]:
    with DB_LOCK:
        rows = conn.execute(
            f"""
            {_USER_SELECT}
            WHERE u.manager_id = ? AND u.archived_at IS NULL
            ORDER BY u.display_name COLLATE NOCASE ASC, u.id ASC
            """,
            (int(manager_id),),
        ).fetchall()
    return [serialize_user(r) for r in rows]


def get_descendant_ids(conn: sqlite3.Connection, root_user_id: int) -> Set[int]:
    """Return active descendant user IDs (any depth) reporting up to `root_user_id`."""
    with DB_LOCK:
        rows = conn.execute(
            """
            WITH RECURSIVE sub(id) AS (
              SELECT id FROM users WHERE manager_id = ? AND archived_at IS NULL
              UNION
              SELECT u.id FROM users u JOIN sub ON u.manager_id = sub.id WHERE u.archived_at IS NULL
            )
            SELECT id FROM sub
            """,
            (int(root_user_id),),
        ).fetchall()
    return {int(r[0]) for r in rows}


def get_ancestor_ids(conn: sqlite3.Connection, user_id: int) -> List[int]:
    """Return ordered list of active manager IDs above `user_id` (direct manager first)."""
    uid = int(user_id)
    with DB_LOCK:
        rows = conn.execute(
            """
            WITH RECURSIVE chain(id, manager_id, archived_at, depth) AS (
              SELECT id, manager_id, archived_at, 0 FROM users WHERE id = ?
              UNION ALL
              SELECT u.id, u.manager_id, u.archived_at, c.depth + 1
              FROM users u
              JOIN chain c ON u.id = c.manager_id
              WHERE c.manager_id IS NOT NULL AND c.depth < 64
            )
            SELECT id, archived_at FROM chain WHERE depth > 0 ORDER BY depth ASC
            """,
            (uid,),
        ).fetchall()
    ancestors: List[int] = []
    seen: Set[int] = {uid}
    for r in rows:
        mid_int = int(r[0])
        if mid_int in seen:
            break
        seen.add(mid_int)
        if r[1] is None:
            ancestors.append(mid_int)
    return ancestors


def _validate_manager_assignment(
    conn: sqlite3.Connection,
    manager_id: Optional[int],
    target_user_id: Optional[int] = None,
) -> Optional[int]:
    if manager_id is None or manager_id == "":
        return None
    try:
        mid = int(manager_id)
    except (TypeError, ValueError) as exc:
        raise ValidationError("Invalid manager_id.") from exc
    if target_user_id is not None and mid == int(target_user_id):
        raise ConflictError("A user cannot be their own manager.")
    mgr = conn.execute(
        "SELECT id, archived_at FROM users WHERE id = ?", (mid,)
    ).fetchone()
    if mgr is None:
        raise NotFoundError("Manager account not found.")
    if mgr["archived_at"] is not None:
        raise ConflictError("Cannot assign an archived user as manager.")

    if target_user_id is not None:
        # Cycle check: target_user_id must not appear anywhere in mid's ancestor chain.
        anc_rows = conn.execute(
            """
            WITH RECURSIVE anc(id) AS (
              SELECT manager_id FROM users WHERE id = ?
              UNION
              SELECT u.manager_id FROM users u JOIN anc ON u.id = anc.id WHERE u.manager_id IS NOT NULL
            )
            SELECT id FROM anc WHERE id IS NOT NULL
            """,
            (mid,),
        ).fetchall()
        if any(int(r[0]) == int(target_user_id) for r in anc_rows):
            raise ConflictError("Reporting hierarchy cycle detected.")
    return mid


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

    now = utc_now_iso()
    with DB_LOCK:
        if updates:
            updates.append("updated_at = ?")
            params.append(now)
            params.append(int(user_id))
            with conn:
                cur = conn.execute(
                    f"UPDATE users SET {', '.join(updates)} WHERE id = ?",
                    tuple(params),
                )
                if cur.rowcount == 0:
                    raise NotFoundError("User not found.")
        return get_user_by_id(conn, int(user_id))


def set_mentor_listing_opt_in(
    conn: sqlite3.Connection, user_id: int, opt_in: Any
) -> Dict[str, Any]:
    flag = _parse_bool_flag(opt_in)
    now = utc_now_iso()
    with DB_LOCK:
        with conn:
            cur = conn.execute(
                "UPDATE users SET mentor_listing_opt_in = ?, updated_at = ? WHERE id = ?",
                (1 if flag else 0, now, int(user_id)),
            )
            if cur.rowcount == 0:
                raise NotFoundError("User not found.")
            record_security_event(
                conn,
                "mentor_opt_in_updated",
                actor_id=int(user_id),
                subject_id=int(user_id),
                meta={"opt_in": flag},
            )
    perf_cache.bump_org(conn)
    return get_user_by_id(conn, int(user_id))


def create_user(
    conn: sqlite3.Connection,
    display_name: Any,
    email: Any = None,
    job_title: Any = "",
    manager_id: Any = None,
    is_super_admin: Any = False,
    can_author_curricula: Any = False,
    mentor_listing_opt_in: Any = False,
    username: Any = None,
    password: Any = None,
    must_change: Any = False,
    actor_id: Optional[int] = None,
) -> Dict[str, Any]:
    from lc_engine.identity.local import hash_password, validate_password, validate_username

    clean_name = validate_display_name(display_name)
    clean_email = validate_email(email)
    clean_title = validate_job_title(job_title)
    flag_admin = _parse_bool_flag(is_super_admin, False)
    flag_author = _parse_bool_flag(can_author_curricula, False)
    flag_mentor = _parse_bool_flag(mentor_listing_opt_in, False)
    flag_must_change = _parse_bool_flag(must_change, False)

    clean_username: Optional[str] = None
    pw_hash: Optional[str] = None
    if (username is not None and str(username).strip() != "") or (password is not None and str(password) != ""):
        clean_username = validate_username(username)
        clean_pw = validate_password(password, has_mfa=False)
        pw_hash = hash_password(clean_pw)  # Strictly outside DB_LOCK

    now = utc_now_iso()
    with DB_LOCK:
        clean_mgr = _validate_manager_assignment(conn, manager_id, target_user_id=None)
        if clean_email is not None:
            dup_email = conn.execute(
                "SELECT 1 FROM users WHERE email = ? COLLATE NOCASE", (clean_email,)
            ).fetchone()
            if dup_email is not None:
                raise ConflictError("A user with that email already exists.")
        if clean_username is not None:
            dup_user = conn.execute(
                "SELECT 1 FROM local_credentials WHERE username = ? COLLATE NOCASE", (clean_username,)
            ).fetchone()
            if dup_user is not None:
                raise ConflictError("A user with that username already exists.")

        try:
            with conn:
                cur = conn.execute(
                    """
                    INSERT INTO users (
                      display_name, email, job_title, manager_id,
                      is_super_admin, can_author_curricula, mentor_listing_opt_in,
                      celebrations_json, created_at, updated_at
                    )
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        clean_name,
                        clean_email,
                        clean_title,
                        clean_mgr,
                        1 if flag_admin else 0,
                        1 if flag_author else 0,
                        1 if flag_mentor else 0,
                        _initial_celebrations_json(),
                        now,
                        now,
                    ),
                )
                uid = int(cur.lastrowid)
                if clean_username is not None and pw_hash is not None:
                    conn.execute(
                        """
                        INSERT INTO local_credentials (user_id, username, password_hash, must_change, updated_at)
                        VALUES (?, ?, ?, ?, ?)
                        """,
                        (uid, clean_username, pw_hash, 1 if flag_must_change else 0, now),
                    )
                    conn.execute(
                        """
                        INSERT INTO user_identities (provider, subject, user_id, created_at)
                        VALUES ('local', ?, ?, ?)
                        """,
                        (clean_username.lower(), uid, now),
                    )
                record_security_event(
                    conn,
                    "user_created",
                    actor_id=actor_id,
                    subject_id=uid,
                    meta={"is_super_admin": flag_admin, "can_author_curricula": flag_author},
                )
        except DB_INTEGRITY_ERRORS as exc:
            raise ConflictError("User creation conflicted with an existing email or username.") from exc
    perf_cache.bump_org(conn)
    return get_user_by_id(conn, uid)


def update_user(
    conn: sqlite3.Connection,
    target_user_id: int,
    display_name: Any = _UNSET,
    email: Any = _UNSET,
    job_title: Any = _UNSET,
    manager_id: Any = _UNSET,
    is_super_admin: Any = _UNSET,
    can_author_curricula: Any = _UNSET,
    mentor_listing_opt_in: Any = _UNSET,
    username: Any = _UNSET,
    password: Any = _UNSET,
    must_change: Any = _UNSET,
    actor_id: Optional[int] = None,
) -> Dict[str, Any]:
    from lc_engine.identity.local import hash_password, validate_password, validate_username
    from lc_engine.identity.throttle import account_throttle_keys, clear_throttle_keys

    uid = int(target_user_id)
    updates: List[str] = []
    params: List[Any] = []

    if display_name is not _UNSET and display_name is not None:
        updates.append("display_name = ?")
        params.append(validate_display_name(display_name))
    clean_email_update: Any = _UNSET
    if email is not _UNSET:
        clean_email_update = validate_email(email)
        updates.append("email = ?")
        params.append(clean_email_update)
    if job_title is not _UNSET and job_title is not None:
        updates.append("job_title = ?")
        params.append(validate_job_title(job_title))

    new_admin: Optional[bool] = None
    if is_super_admin is not _UNSET and is_super_admin is not None:
        new_admin = _parse_bool_flag(is_super_admin)
        updates.append("is_super_admin = ?")
        params.append(1 if new_admin else 0)

    new_author: Optional[bool] = None
    if can_author_curricula is not _UNSET and can_author_curricula is not None:
        new_author = _parse_bool_flag(can_author_curricula)
        updates.append("can_author_curricula = ?")
        params.append(1 if new_author else 0)

    if mentor_listing_opt_in is not _UNSET and mentor_listing_opt_in is not None:
        updates.append("mentor_listing_opt_in = ?")
        params.append(1 if _parse_bool_flag(mentor_listing_opt_in) else 0)

    has_mfa_existing = False
    if password is not _UNSET and password is not None and str(password) != "":
        with DB_LOCK:
            mfa_row = conn.execute(
                "SELECT totp_enabled_at FROM local_credentials WHERE user_id = ?", (uid,)
            ).fetchone()
            has_mfa_existing = bool(mfa_row and mfa_row["totp_enabled_at"])
        new_pw_hash: Optional[str] = hash_password(
            validate_password(password, has_mfa=has_mfa_existing)
        )  # Outside DB_LOCK
    else:
        new_pw_hash = None

    new_must_change: Optional[bool] = None
    if must_change is not _UNSET and must_change is not None:
        new_must_change = _parse_bool_flag(must_change)

    clean_username: Optional[str] = None
    if username is not _UNSET and username is not None and str(username).strip() != "":
        clean_username = validate_username(username)

    now = utc_now_iso()
    with DB_LOCK:
        existing = conn.execute("SELECT * FROM users WHERE id = ?", (uid,)).fetchone()
        if existing is None:
            raise NotFoundError("User not found.")

        if clean_email_update is not _UNSET and clean_email_update is not None:
            dup_email = conn.execute(
                "SELECT 1 FROM users WHERE email = ? COLLATE NOCASE AND id != ?",
                (clean_email_update, uid),
            ).fetchone()
            if dup_email is not None:
                raise ConflictError("A user with that email already exists.")

        if (
            new_admin is False
            and int(existing["is_super_admin"]) == 1
            and existing["archived_at"] is None
        ):
            admin_count = conn.execute(
                "SELECT COUNT(*) FROM users WHERE is_super_admin = 1 AND archived_at IS NULL"
            ).fetchone()[0]
            if admin_count <= 1:
                raise ConflictError("Cannot demote the last remaining active Org Admin.")

        mgr_changed = False
        if manager_id is not _UNSET:
            clean_mgr = _validate_manager_assignment(conn, manager_id, target_user_id=uid)
            updates.append("manager_id = ?")
            params.append(clean_mgr)
            mgr_changed = clean_mgr != existing["manager_id"]

        cred_row = conn.execute(
            "SELECT username FROM local_credentials WHERE user_id = ?", (uid,)
        ).fetchone()
        if new_pw_hash is not None and cred_row is None and clean_username is None:
            raise ValidationError("username is required when adding local password credentials.")

        priv_dropped = (
            (new_admin is False and int(existing["is_super_admin"]) == 1)
            or (new_author is False and int(existing["can_author_curricula"]) == 1)
        )
        invalidate_sessions = bool(new_pw_hash is not None or priv_dropped or mgr_changed)

        try:
            with conn:
                if updates:
                    updates.append("updated_at = ?")
                    params.append(now)
                    params.append(uid)
                    conn.execute(
                        f"UPDATE users SET {', '.join(updates)} WHERE id = ?",
                        tuple(params),
                    )
                if new_pw_hash is not None:
                    uname = clean_username or (str(cred_row["username"]) if cred_row else "")
                    mc_val = 1 if (new_must_change is True) else 0
                    if cred_row is None:
                        conn.execute(
                            """
                            INSERT INTO local_credentials (user_id, username, password_hash, must_change, updated_at)
                            VALUES (?, ?, ?, ?, ?)
                            """,
                            (uid, uname, new_pw_hash, mc_val, now),
                        )
                        conn.execute(
                            """
                            INSERT INTO user_identities (provider, subject, user_id, created_at)
                            VALUES ('local', ?, ?, ?)
                            ON CONFLICT(provider, subject) DO UPDATE SET user_id = excluded.user_id
                            """,
                            (uname.lower(), uid, now),
                        )
                    else:
                        if new_must_change is not None:
                            conn.execute(
                                "UPDATE local_credentials SET username = ?, password_hash = ?, must_change = ?, updated_at = ? WHERE user_id = ?",
                                (uname, new_pw_hash, mc_val, now, uid),
                            )
                        else:
                            conn.execute(
                                "UPDATE local_credentials SET username = ?, password_hash = ?, updated_at = ? WHERE user_id = ?",
                                (uname, new_pw_hash, now, uid),
                            )
                        conn.execute(
                            "UPDATE user_identities SET subject = ? WHERE provider = 'local' AND user_id = ?",
                            (uname.lower(), uid),
                        )
                    clear_throttle_keys(conn, account_throttle_keys(uname))
                elif clean_username is not None and cred_row is not None:
                    conn.execute(
                        "UPDATE local_credentials SET username = ?, updated_at = ? WHERE user_id = ?",
                        (clean_username, now, uid),
                    )
                    conn.execute(
                        "UPDATE user_identities SET subject = ? WHERE provider = 'local' AND user_id = ?",
                        (clean_username.lower(), uid),
                    )
                elif new_must_change is not None and cred_row is not None:
                    conn.execute(
                        "UPDATE local_credentials SET must_change = ?, updated_at = ? WHERE user_id = ?",
                        (1 if new_must_change else 0, now, uid),
                    )

                if invalidate_sessions:
                    conn.execute("DELETE FROM sessions WHERE user_id = ?", (uid,))
                    conn.execute("DELETE FROM mfa_challenges WHERE user_id = ?", (uid,))

                record_security_event(
                    conn,
                    "user_updated",
                    actor_id=actor_id,
                    subject_id=uid,
                    meta={
                        "password_reset": new_pw_hash is not None,
                        "privilege_changed": bool(
                            new_admin is not None or new_author is not None
                        ),
                        "manager_changed": mgr_changed,
                    },
                )
        except DB_INTEGRITY_ERRORS as exc:
            raise ConflictError("Update conflicted with an existing email or username.") from exc

    perf_cache.bump_org(conn)
    return get_user_by_id(conn, uid)


def archive_user(
    conn: sqlite3.Connection, target_user_id: int, acting_admin_id: int
) -> Dict[str, Any]:
    """Soft-archive a user (revoking sessions & cancelling open sign-off requests)."""
    uid = int(target_user_id)
    if uid == int(acting_admin_id):
        raise ConflictError("Cannot archive your own active admin account.")

    now = utc_now_iso()
    with DB_LOCK:
        existing = conn.execute("SELECT * FROM users WHERE id = ?", (uid,)).fetchone()
        if existing is None:
            raise NotFoundError("User not found.")
        if int(existing["is_super_admin"]) == 1 and existing["archived_at"] is None:
            admin_count = conn.execute(
                "SELECT COUNT(*) FROM users WHERE is_super_admin = 1 AND archived_at IS NULL"
            ).fetchone()[0]
            if admin_count <= 1:
                raise ConflictError("Cannot archive the last remaining active Org Admin.")

        cred = conn.execute(
            "SELECT username FROM local_credentials WHERE user_id = ?", (uid,)
        ).fetchone()
        with conn:
            conn.execute(
                "UPDATE users SET archived_at = ?, updated_at = ? WHERE id = ?",
                (now, now, uid),
            )
            conn.execute("DELETE FROM sessions WHERE user_id = ?", (uid,))
            conn.execute("DELETE FROM mfa_challenges WHERE user_id = ?", (uid,))
            if cred is not None:
                from lc_engine.identity.throttle import account_throttle_keys

                t_keys = account_throttle_keys(str(cred["username"]))
                if t_keys:
                    ph = ",".join("?" for _ in t_keys)
                    conn.execute(f"DELETE FROM auth_throttle WHERE key IN ({ph})", tuple(t_keys))
            conn.execute(
                """
                UPDATE signoff_requests
                SET status = 'cancelled', resolved_at = ?
                WHERE status = 'pending' AND (learner_id = ? OR approver_id = ?)
                """,
                (now, uid, uid),
            )
            record_security_event(
                conn, "user_archived", actor_id=int(acting_admin_id), subject_id=uid
            )
    perf_cache.bump_org(conn)
    return get_user_by_id(conn, uid)


def restore_user(
    conn: sqlite3.Connection, target_user_id: int, actor_id: Optional[int] = None
) -> Dict[str, Any]:
    """Restore an archived user back to active status."""
    uid = int(target_user_id)
    now = utc_now_iso()
    with DB_LOCK:
        existing = conn.execute("SELECT * FROM users WHERE id = ?", (uid,)).fetchone()
        if existing is None:
            raise NotFoundError("User not found.")
        with conn:
            conn.execute(
                "UPDATE users SET archived_at = NULL, updated_at = ? WHERE id = ?",
                (now, uid),
            )
            record_security_event(conn, "user_restored", actor_id=actor_id, subject_id=uid)
    perf_cache.bump_org(conn)
    return get_user_by_id(conn, uid)


def purge_archived_user(
    conn: sqlite3.Connection, target_user_id: int, actor_id: int
) -> Dict[str, Any]:
    """Permanently purge an archived user while anonymizing approver_id on coworkers' endorsements.

    Super Admin only. Requires `archived_at IS NOT NULL`. Coworkers keep all earned
    mastery and 2-peer quorum; purged approver displays as `"Former member"`.
    """
    uid = int(target_user_id)
    aid = int(actor_id)
    if uid == aid:
        raise ConflictError("Cannot purge your own account.")

    with DB_LOCK:
        actor = conn.execute(
            "SELECT id, is_super_admin, archived_at FROM users WHERE id = ?", (aid,)
        ).fetchone()
        if actor is None or actor["archived_at"] is not None or int(actor["is_super_admin"]) != 1:
            raise ForbiddenError("Only an active Org Admin can permanently purge an archived user.")

        target = conn.execute(
            "SELECT id, is_super_admin, archived_at FROM users WHERE id = ?", (uid,)
        ).fetchone()
        if target is None:
            raise NotFoundError("User not found.")
        if target["archived_at"] is None:
            raise ConflictError("User must be archived before permanent purge.")

        remaining_admins = conn.execute(
            "SELECT COUNT(*) FROM users WHERE is_super_admin = 1 AND archived_at IS NULL AND id != ?",
            (uid,),
        ).fetchone()[0]
        if remaining_admins < 1:
            raise ConflictError("Cannot purge when no active Org Admin remains.")

        cred_row = conn.execute(
            "SELECT username FROM local_credentials WHERE user_id = ?", (uid,)
        ).fetchone()
        with conn:
            # Anonymize coworker endorsements & operational audit FKs so no coworker loses mastery.
            # Stamp one anonymous per-purged-user token so multiple rows by the same purged peer
            # never self-quorum into 2 distinct peers.
            purged_token = f"purged:{secrets.token_hex(8)}"
            conn.execute(
                "UPDATE endorsements SET approver_id = NULL, purged_approver_token = ? WHERE approver_id = ?",
                (purged_token, uid),
            )
            conn.execute("UPDATE revocation_batches SET target_approver_a = NULL WHERE target_approver_a = ?", (uid,))
            conn.execute("UPDATE revocation_batches SET target_approver_b = NULL WHERE target_approver_b = ?", (uid,))
            conn.execute("UPDATE revocation_batches SET created_by_admin_id = NULL WHERE created_by_admin_id = ?", (uid,))
            conn.execute("UPDATE revocation_batches SET undone_by_admin_id = NULL WHERE undone_by_admin_id = ?", (uid,))
            conn.execute("UPDATE placement_submissions SET reviewed_by_admin_id = NULL WHERE reviewed_by_admin_id = ?", (uid,))
            conn.execute("UPDATE visibility_grants SET granted_by = NULL WHERE granted_by = ?", (uid,))
            conn.execute("UPDATE users SET manager_id = NULL WHERE manager_id = ?", (uid,))
            conn.execute("UPDATE db_packs SET created_by = NULL WHERE created_by = ?", (uid,))
            conn.execute("UPDATE db_packs SET updated_by = NULL WHERE updated_by = ?", (uid,))
            conn.execute(
                "UPDATE db_packs SET owner_user_id = NULL WHERE scope = 'shared_db' AND owner_user_id = ?",
                (uid,),
            )
            conn.execute("UPDATE curriculum_assignments SET assigned_by = NULL WHERE assigned_by = ?", (uid,))

            # Delete owned individual DB packs and direct curriculum assignments for the purged user.
            conn.execute("DELETE FROM curriculum_assignments WHERE target_user_id = ?", (uid,))
            conn.execute(
                "DELETE FROM db_packs WHERE scope = 'individual' AND owner_user_id = ?",
                (uid,),
            )

            # Clear signoff_requests referencing target's own endorsements before deleting endorsements.
            conn.execute(
                """
                UPDATE signoff_requests
                SET endorsement_id = NULL
                WHERE endorsement_id IN (SELECT id FROM endorsements WHERE learner_id = ?)
                """,
                (uid,),
            )
            conn.execute("DELETE FROM signoff_requests WHERE learner_id = ? OR approver_id = ?", (uid, uid))
            conn.execute("DELETE FROM endorsements WHERE learner_id = ?", (uid,))
            conn.execute("DELETE FROM placement_submissions WHERE learner_id = ?", (uid,))
            conn.execute("DELETE FROM active_skills WHERE user_id = ?", (uid,))
            conn.execute("DELETE FROM user_tree_preferences WHERE user_id = ?", (uid,))
            conn.execute("DELETE FROM visibility_grants WHERE viewer_id = ? OR subject_root_id = ?", (uid, uid))
            conn.execute("DELETE FROM sessions WHERE user_id = ?", (uid,))
            conn.execute("DELETE FROM mfa_challenges WHERE user_id = ?", (uid,))
            if cred_row is not None:
                from lc_engine.identity.throttle import account_throttle_keys

                t_keys = account_throttle_keys(str(cred_row["username"]))
                if t_keys:
                    ph = ",".join("?" for _ in t_keys)
                    conn.execute(f"DELETE FROM auth_throttle WHERE key IN ({ph})", tuple(t_keys))
            conn.execute("DELETE FROM local_credentials WHERE user_id = ?", (uid,))
            conn.execute("DELETE FROM user_identities WHERE user_id = ?", (uid,))
            conn.execute("DELETE FROM users WHERE id = ?", (uid,))
            record_security_event(
                conn,
                "user_purged",
                actor_id=aid,
                subject_id=uid,
            )

    perf_cache.bump_org(conn)
    perf_cache.bump_endorsements(conn)
    return {"ok": True, "purged_user_id": uid}


def import_users_csv(
    conn: sqlite3.Connection, csv_text: Any, actor_id: Optional[int] = None
) -> Dict[str, Any]:
    """Bulk-create/update users and `manager_email` links from CSV text."""
    if not isinstance(csv_text, str) or not csv_text.strip():
        raise ValidationError("csv_text is required.")

    reader = csv.DictReader(io.StringIO(csv_text.strip()))
    if not reader.fieldnames:
        raise ValidationError("CSV must include a header row.")

    norm_rows: List[Tuple[int, Dict[str, str]]] = []
    for idx, raw_row in enumerate(reader, start=2):
        cleaned = {
            str(k or "").strip().lower(): str(v or "").strip()
            for k, v in raw_row.items()
            if k is not None
        }
        if any(cleaned.values()):
            norm_rows.append((idx, cleaned))

    if not norm_rows:
        raise ValidationError("CSV contained no user rows.")

    created = 0
    updated = 0
    skipped = 0
    errors: List[str] = []
    now = utc_now_iso()

    pending_manager_links: List[Tuple[int, int, str]] = []  # (line_no, user_id, manager_email)

    with DB_LOCK:
        for line_no, row in norm_rows:
            raw_name = row.get("display_name") or row.get("name") or ""
            raw_email = row.get("email") or ""
            raw_title = row.get("job_title") or ""
            raw_mgr_email = row.get("manager_email") or ""
            has_admin_col = "is_super_admin" in row and row["is_super_admin"] != ""
            has_author_col = "can_author_curricula" in row and row["can_author_curricula"] != ""
            try:
                clean_name = validate_display_name(raw_name)
                clean_email = validate_email(raw_email) if raw_email else None
                clean_title = validate_job_title(raw_title)
                parsed_admin = _parse_bool_flag(row["is_super_admin"]) if has_admin_col else None
                parsed_author = _parse_bool_flag(row["can_author_curricula"]) if has_author_col else None
            except ValidationError as exc:
                skipped += 1
                errors.append(f"Row {line_no}: {exc}")
                continue

            existing = None
            if clean_email:
                existing = conn.execute(
                    "SELECT id, is_super_admin, can_author_curricula, archived_at FROM users WHERE email = ? COLLATE NOCASE",
                    (clean_email,),
                ).fetchone()
            if existing is not None:
                uid = int(existing["id"])
                eff_admin = bool(parsed_admin) if parsed_admin is not None else bool(existing["is_super_admin"])
                eff_author = bool(parsed_author) if parsed_author is not None else bool(existing["can_author_curricula"])
                if (
                    bool(existing["is_super_admin"])
                    and not eff_admin
                    and existing["archived_at"] is None
                ):
                    admin_count = conn.execute(
                        "SELECT COUNT(*) FROM users WHERE is_super_admin = 1 AND archived_at IS NULL"
                    ).fetchone()[0]
                    if admin_count <= 1:
                        skipped += 1
                        errors.append(f"Row {line_no}: Cannot demote the last remaining active Org Admin.")
                        continue
                priv_dropped = (
                    (bool(existing["is_super_admin"]) and not eff_admin)
                    or (bool(existing["can_author_curricula"]) and not eff_author)
                )
                with conn:
                    conn.execute(
                        """
                        UPDATE users
                        SET display_name = ?, job_title = ?, is_super_admin = ?,
                            can_author_curricula = ?, updated_at = ?
                        WHERE id = ?
                        """,
                        (
                            clean_name,
                            clean_title,
                            1 if eff_admin else 0,
                            1 if eff_author else 0,
                            now,
                            uid,
                        ),
                    )
                    if priv_dropped:
                        conn.execute("DELETE FROM sessions WHERE user_id = ?", (uid,))
                    updated += 1
            else:
                eff_admin = bool(parsed_admin) if parsed_admin is not None else False
                eff_author = bool(parsed_author) if parsed_author is not None else False
                with conn:
                    cur = conn.execute(
                        """
                        INSERT INTO users (
                          display_name, email, job_title, manager_id,
                          is_super_admin, can_author_curricula, mentor_listing_opt_in,
                          celebrations_json, created_at, updated_at
                        )
                        VALUES (?, ?, ?, NULL, ?, ?, 0, ?, ?, ?)
                        """,
                        (
                            clean_name,
                            clean_email,
                            clean_title,
                            1 if eff_admin else 0,
                            1 if eff_author else 0,
                            _initial_celebrations_json(),
                            now,
                            now,
                        ),
                    )
                    uid = int(cur.lastrowid)
                    created += 1

            if raw_mgr_email:
                pending_manager_links.append((line_no, uid, raw_mgr_email.strip().lower()))

        for line_no, uid, mgr_email in pending_manager_links:
            mgr_row = conn.execute(
                "SELECT id FROM users WHERE email = ? COLLATE NOCASE AND archived_at IS NULL",
                (mgr_email,),
            ).fetchone()
            if mgr_row is None:
                errors.append(f"Row {line_no}: Manager email '{mgr_email}' not found.")
                continue
            try:
                old_mgr_row = conn.execute("SELECT manager_id FROM users WHERE id = ?", (uid,)).fetchone()
                mgr_id = _validate_manager_assignment(conn, int(mgr_row["id"]), target_user_id=uid)
                mgr_changed = old_mgr_row is not None and old_mgr_row["manager_id"] != mgr_id
                with conn:
                    conn.execute(
                        "UPDATE users SET manager_id = ?, updated_at = ? WHERE id = ?",
                        (mgr_id, now, uid),
                    )
                    if mgr_changed:
                        conn.execute("DELETE FROM sessions WHERE user_id = ?", (uid,))
            except (ConflictError, ValidationError, NotFoundError) as exc:
                errors.append(f"Row {line_no}: {exc}")

        record_security_event(
            conn,
            "users_csv_imported",
            actor_id=actor_id,
            meta={"created": created, "updated": updated, "skipped": skipped},
        )

    perf_cache.bump_org(conn)
    return {"created": created, "updated": updated, "skipped": skipped, "errors": errors}


# ---------------------------------------------------------------------------
# Expiring visibility grants (dotted-line / HRBP)
# ---------------------------------------------------------------------------


def _parse_future_iso(raw: Any, field_name: str) -> str:
    if not isinstance(raw, str) or not raw.strip():
        raise ValidationError(f"{field_name} is required.")
    s = raw.strip()
    if len(s) == 10 and s[4] == "-" and s[7] == "-":
        s = f"{s}T23:59:59Z"
    norm = s[:-1] + "+00:00" if s.endswith("Z") else s
    try:
        dt = datetime.fromisoformat(norm)
    except ValueError as exc:
        raise ValidationError(f"Invalid ISO timestamp for {field_name}.") from exc
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    dt_utc = dt.astimezone(timezone.utc)
    if dt_utc <= datetime.now(timezone.utc):
        raise ValidationError(f"{field_name} must be in the future.")
    return dt_utc.strftime("%Y-%m-%dT%H:%M:%SZ")


def create_visibility_grant(
    conn: sqlite3.Connection,
    viewer_id: Any,
    subject_root_id: Any,
    include_subtree: Any = True,
    granted_by: Optional[int] = None,
    expires_at: Any = None,
    expires_days: Any = None,
) -> Dict[str, Any]:
    try:
        vid = int(viewer_id)
        sid = int(subject_root_id)
    except (TypeError, ValueError) as exc:
        raise ValidationError("viewer_id and subject_root_id must be valid integers.") from exc
    inc_sub = _parse_bool_flag(include_subtree, True)

    if expires_at is not None and str(expires_at).strip():
        exp_iso = _parse_future_iso(expires_at, "expires_at")
    else:
        days = 90 if expires_days is None else int(expires_days)
        if days < 1 or days > 3650:
            raise ValidationError("expires_days must be between 1 and 3650.")
        exp_iso = (datetime.now(timezone.utc) + timedelta(days=days)).strftime("%Y-%m-%dT%H:%M:%SZ")

    now = utc_now_iso()
    with DB_LOCK:
        v_row = conn.execute("SELECT id, archived_at FROM users WHERE id = ?", (vid,)).fetchone()
        s_row = conn.execute("SELECT id, archived_at FROM users WHERE id = ?", (sid,)).fetchone()
        if v_row is None or s_row is None:
            raise NotFoundError("Viewer or subject user not found.")
        if v_row["archived_at"] is not None or s_row["archived_at"] is not None:
            raise ConflictError("Cannot create visibility grant for an archived user.")

        with conn:
            cur = conn.execute(
                """
                INSERT INTO visibility_grants
                  (viewer_id, subject_root_id, include_subtree, granted_by, created_at, expires_at, revoked_at)
                VALUES (?, ?, ?, ?, ?, ?, NULL)
                """,
                (vid, sid, 1 if inc_sub else 0, granted_by, now, exp_iso),
            )
            gid = int(cur.lastrowid)
            record_security_event(
                conn,
                "visibility_grant_created",
                actor_id=granted_by,
                subject_id=sid,
                meta={"viewer_id": vid, "include_subtree": inc_sub, "grant_id": gid},
            )
    grants = list_visibility_grants(conn)
    return next(g for g in grants if g["id"] == gid)


def revoke_visibility_grant(
    conn: sqlite3.Connection, grant_id: int, actor_id: Optional[int] = None
) -> Dict[str, Any]:
    gid = int(grant_id)
    now = utc_now_iso()
    with DB_LOCK:
        row = conn.execute("SELECT * FROM visibility_grants WHERE id = ?", (gid,)).fetchone()
        if row is None:
            raise NotFoundError("Visibility grant not found.")
        if row["revoked_at"] is not None:
            raise ConflictError("Visibility grant has already been revoked.")
        with conn:
            conn.execute(
                "UPDATE visibility_grants SET revoked_at = ? WHERE id = ?",
                (now, gid),
            )
            record_security_event(
                conn,
                "visibility_grant_revoked",
                actor_id=actor_id,
                subject_id=int(row["subject_root_id"]),
                meta={"viewer_id": int(row["viewer_id"]), "grant_id": gid},
            )
    return {"ok": True, "id": gid, "revoked_at": now}


def list_visibility_grants(conn: sqlite3.Connection) -> List[Dict[str, Any]]:
    now = utc_now_iso()
    with DB_LOCK:
        rows = conn.execute(
            """
            SELECT g.*,
                   vu.display_name AS viewer_name,
                   su.display_name AS subject_root_name,
                   gu.display_name AS granted_by_name
            FROM visibility_grants g
            JOIN users vu ON vu.id = g.viewer_id
            JOIN users su ON su.id = g.subject_root_id
            LEFT JOIN users gu ON gu.id = g.granted_by
            ORDER BY g.id DESC
            """
        ).fetchall()
    return [
        {
            "id": r["id"],
            "viewer_id": r["viewer_id"],
            "viewer_name": r["viewer_name"],
            "subject_root_id": r["subject_root_id"],
            "subject_root_name": r["subject_root_name"],
            "include_subtree": bool(r["include_subtree"]),
            "granted_by": r["granted_by"],
            "granted_by_name": r["granted_by_name"] or ("Former member" if r["granted_by"] else None),
            "created_at": r["created_at"],
            "expires_at": r["expires_at"],
            "revoked_at": r["revoked_at"],
            "active": bool(r["revoked_at"] is None and r["expires_at"] > now),
        }
        for r in rows
    ]
