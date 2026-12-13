#!/usr/bin/env python3
"""Break-glass CLI tool to create or reset a WorkCurriculum Super Admin (password + optional TOTP reset).

Usage:
  python3 scripts/create_admin.py --username admin --display-name "Org Admin"
  python3 scripts/create_admin.py --username admin --reset-totp
  python3 scripts/create_admin.py --username admin --password "..." --db /app/data/workcurriculum.db
"""

from __future__ import annotations

import argparse
import getpass
import sys
from pathlib import Path
from typing import Optional, Sequence

ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from lc_engine import audit_log, db, org  # noqa: E402
from lc_engine.errors import AppError, ValidationError  # noqa: E402
from lc_engine.identity import local, sessions, throttle  # noqa: E402


def create_or_reset_admin_cli(
    username: str,
    password: str,
    display_name: Optional[str] = None,
    email: Optional[str] = None,
    reset_totp: bool = False,
    db_path: Optional[Path] = None,
    key_file: Optional[Path] = None,
) -> str:
    """Create a new Super Admin or reset an existing user's password/Super Admin status."""
    clean_username = local.validate_username(username)
    clean_password = local.validate_password(password)
    clean_email = org.validate_email(email) if email else None
    pw_hash = local.hash_password(clean_password)  # Strictly outside DB_LOCK

    target_db = Path(db_path) if db_path is not None else db.get_db_path()
    conn = db.init_db(db.get_connection(target_db, key_file=key_file))
    try:
        now = db.utc_now_iso()
        with db.DB_LOCK:
            existing = conn.execute(
                """
                SELECT lc.user_id, u.display_name
                FROM local_credentials lc
                JOIN users u ON u.id = lc.user_id
                WHERE lc.username = ? COLLATE NOCASE
                """,
                (clean_username,),
            ).fetchone()
            if existing is None:
                clean_name = org.validate_display_name(display_name or clean_username)
                with conn:
                    cur = conn.execute(
                        """
                        INSERT INTO users (
                          display_name, email, job_title, manager_id,
                          is_super_admin, can_author_curricula, mentor_listing_opt_in,
                          archived_at, created_at, updated_at
                        )
                        VALUES (?, ?, '', NULL, 1, 0, 0, NULL, ?, ?)
                        """,
                        (clean_name, clean_email, now, now),
                    )
                    uid = int(cur.lastrowid)
                    conn.execute(
                        """
                        INSERT INTO local_credentials (user_id, username, password_hash, must_change, updated_at)
                        VALUES (?, ?, ?, 0, ?)
                        """,
                        (uid, clean_username, pw_hash, now),
                    )
                    conn.execute(
                        """
                        INSERT INTO user_identities (provider, subject, user_id, created_at)
                        VALUES ('local', ?, ?, ?)
                        """,
                        (clean_username.lower(), uid, now),
                    )
                    conn.execute("DELETE FROM app_meta WHERE key = ?", (local.SETUP_TOKEN_META_KEY,))
                    audit_log.record_security_event(
                        conn, "cli_admin_created", actor_id=uid, subject_id=uid
                    )
                return f"Created Super Admin '{clean_name}' (username: {clean_username})."

            uid = int(existing["user_id"])
            shown_name = str(existing["display_name"])
            with conn:
                conn.execute(
                    "UPDATE users SET is_super_admin = 1, archived_at = NULL, updated_at = ? WHERE id = ?",
                    (now, uid),
                )
                if reset_totp:
                    conn.execute(
                        """
                        UPDATE local_credentials
                        SET password_hash = ?, totp_secret = NULL, totp_enabled_at = NULL,
                            totp_last_step = NULL, recovery_codes_json = NULL,
                            must_change = 0, updated_at = ?
                        WHERE user_id = ?
                        """,
                        (pw_hash, now, uid),
                    )
                else:
                    conn.execute(
                        "UPDATE local_credentials SET password_hash = ?, must_change = 0, updated_at = ? WHERE user_id = ?",
                        (pw_hash, now, uid),
                    )
                audit_log.record_security_event(
                    conn,
                    "cli_admin_reset",
                    actor_id=uid,
                    subject_id=uid,
                    meta={"reset_totp": bool(reset_totp)},
                )
            throttle.clear_throttle_keys(conn, throttle.account_throttle_keys(clean_username))
            sessions.revoke_all_user_sessions(conn, uid)
            return f"Updated Super Admin '{shown_name}' (username: {clean_username}); sessions revoked."
    finally:
        conn.close()


def _prompt_password() -> str:
    p1 = getpass.getpass("New password (>= 15 chars): ")
    local.validate_password(p1, has_mfa=False)
    p2 = getpass.getpass("Confirm password: ")
    if p1 != p2:
        raise ValidationError("Passwords do not match.")
    return p1


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = argparse.ArgumentParser(
        description="Break-glass CLI to create or reset a WorkCurriculum Super Admin account."
    )
    parser.add_argument("--username", required=True, help="Local username (3-64 chars).")
    parser.add_argument("--display-name", default=None, help="Display name when creating a new user.")
    parser.add_argument("--email", default=None, help="Optional email address.")
    parser.add_argument(
        "--password",
        default=None,
        help="Password (>= 12 chars; omit to enter interactively without echo).",
    )
    parser.add_argument(
        "--reset-totp",
        action="store_true",
        help="Clear TOTP enrollment and recovery codes when resetting an existing user.",
    )
    parser.add_argument(
        "--db",
        default=None,
        help=f"Path to SQLite database (default: WC_DB_PATH or {db.DEFAULT_DB_PATH}).",
    )
    parser.add_argument(
        "--key-file",
        "--db-key-file",
        dest="key_file",
        default=None,
        help="Path to 256-bit SQLCipher DB key file (default: WC_DB_KEY_FILE).",
    )
    args = parser.parse_args(argv)

    try:
        pw_val = args.password if args.password is not None else _prompt_password()
        target_db = Path(args.db) if args.db else None
        target_key = Path(args.key_file) if args.key_file else None
        msg = create_or_reset_admin_cli(
            username=args.username,
            password=pw_val,
            display_name=args.display_name,
            email=args.email,
            reset_totp=bool(args.reset_totp),
            db_path=target_db,
            key_file=target_key,
        )
    except (AppError, RuntimeError, FileNotFoundError, KeyboardInterrupt, EOFError) as exc:
        err = str(exc) or "Cancelled."
        print(f"Error: {err}", file=sys.stderr)
        return 1

    print(msg)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
