"""Local authentication: NIST SP 800-63B-4 passwords, PBKDF2-SHA256, RFC 6238 TOTP, recovery codes, and bootstrap token."""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import re
import secrets
import sqlite3
import struct
import sys
import time
import urllib.parse
from typing import Any, Callable, Dict, List, Optional, Tuple

from lc_engine.audit_log import record_security_event
from lc_engine.db import DB_LOCK, utc_now_iso
from lc_engine.errors import AuthError, ConflictError, ForbiddenError, NotFoundError, RateLimitError, ValidationError
from lc_engine.identity.qr import encode_qr_matrix
from lc_engine.identity.throttle import (
    _format_wait_duration,
    account_throttle_keys,
    build_throttle_keys,
    clear_account_throttle_keys,
    clear_throttle_keys,
    pre_verify_throttle,
)

USERNAME_RE = re.compile(r"^[a-zA-Z0-9._@-]{3,64}$")
TOTP_CODE_RE = re.compile(r"^\d{6}$")

MIN_PASSWORD_LEN = 12
MIN_SINGLE_FACTOR_PASSWORD_LEN = 15
MIN_TOTP_SECRET_BYTES = 16
MAX_PASSWORD_LEN = 128
DEFAULT_PBKDF2_ITERATIONS = 600_000

SETUP_TOKEN_META_KEY = "setup_token_hash"
VALID_LOCAL_AUTH_MODES = ("enabled", "admins-only", "disabled")

_TOTP_CLOCK: Callable[[], float] = time.time

# Curated common-password blocklist (lowercase); NIST SP 800-63B-4 requires checking known-common passwords.
COMMON_PASSWORDS = frozenset(
    {
        "123456789012",
        "1234567890123",
        "12345678901234",
        "123456789012345",
        "password1234",
        "password12345",
        "password123456",
        "passwordpassword",
        "qwertyuiopas",
        "qwertyuiopasdf",
        "qwerty123456",
        "adminadmin12",
        "adminadminadmin",
        "administrator",
        "administrator1",
        "letmeinplease",
        "welcome12345",
        "welcome123456",
        "workcurriculum",
        "lifecurriculum",
        "changeme1234",
        "changemeplease",
        "iloveyou1234",
        "abc123456789",
        "000000000000",
        "111111111111",
        "aaaaaaaaaaaa",
    }
)

_RECOVERY_ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"


def get_pbkdf2_iterations() -> int:
    raw = os.environ.get("WC_PBKDF2_ITERATIONS", "").strip()
    if not raw:
        return DEFAULT_PBKDF2_ITERATIONS
    try:
        val = int(raw)
        return max(10_000, val)
    except ValueError:
        return DEFAULT_PBKDF2_ITERATIONS


def get_local_auth_mode() -> str:
    mode = os.environ.get("WC_LOCAL_AUTH", "enabled").strip().lower()
    return mode if mode in VALID_LOCAL_AUTH_MODES else "enabled"


def is_admin_mfa_required() -> bool:
    raw = os.environ.get("WC_ADMIN_MFA_REQUIRED", "1").strip().lower()
    return raw not in ("0", "false", "no", "off")


def validate_username(username: Any) -> str:
    if not isinstance(username, str):
        raise ValidationError("Username must be a string.")
    cleaned = username.strip()
    if not USERNAME_RE.match(cleaned):
        raise ValidationError(
            "Username must be 3-64 characters using letters, numbers, '.', '_', '@', or '-'."
        )
    return cleaned


def validate_password(password: Any, *, has_mfa: bool = False) -> str:
    """Validate password per NIST SP 800-63B-4 (>=15 chars single-factor; >=12 chars with MFA; max 128; no composition rules)."""
    if not isinstance(password, str):
        raise ValidationError("Password must be a string.")
    min_len = MIN_PASSWORD_LEN if has_mfa else MIN_SINGLE_FACTOR_PASSWORD_LEN
    if len(password) < min_len:
        if has_mfa:
            raise ValidationError(f"Password must be at least {MIN_PASSWORD_LEN} characters.")
        raise ValidationError(
            f"Single-factor passwords must be at least {MIN_SINGLE_FACTOR_PASSWORD_LEN} characters "
            f"(or at least {MIN_PASSWORD_LEN} characters once 2FA is enabled)."
        )
    if len(password) > MAX_PASSWORD_LEN:
        raise ValidationError(f"Password must be {MAX_PASSWORD_LEN} characters or fewer.")
    if not password.strip():
        raise ValidationError("Password cannot be only whitespace.")
    lowered = password.strip().lower()
    if lowered in COMMON_PASSWORDS or len(set(lowered)) <= 2:
        raise ValidationError("That password is too common or repetitive. Choose a stronger passphrase.")
    return password


def hash_password(password: str) -> str:
    """Hash password with PBKDF2-HMAC-SHA256. MUST be called OUTSIDE DB_LOCK."""
    iters = get_pbkdf2_iterations()
    salt = secrets.token_bytes(16)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, iters)
    return f"pbkdf2_sha256${iters}${salt.hex()}${digest.hex()}"


def verify_password(password: str, stored_hash: str) -> bool:
    """Verify password against versioned PBKDF2 hash. MUST be called OUTSIDE DB_LOCK."""
    if not isinstance(password, str) or not isinstance(stored_hash, str):
        return False
    parts = stored_hash.split("$")
    if len(parts) != 4 or parts[0] != "pbkdf2_sha256":
        return False
    try:
        iters = int(parts[1])
        salt = bytes.fromhex(parts[2])
        expected = bytes.fromhex(parts[3])
    except ValueError:
        return False
    if iters < 10_000 or not salt or not expected:
        return False
    computed = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, iters)
    return hmac.compare_digest(computed, expected)


def dummy_password_work() -> None:
    """Run one PBKDF2 pass on missing usernames to equalize timing."""
    hashlib.pbkdf2_hmac("sha256", b"dummy-password-check", b"0123456789abcdef", get_pbkdf2_iterations())


# ---------------------------------------------------------------------------
# RFC 6238 TOTP & single-use recovery codes (pure stdlib)
# ---------------------------------------------------------------------------


def generate_totp_secret() -> str:
    return base64.b32encode(secrets.token_bytes(20)).decode("ascii").rstrip("=")


def _decode_base32_secret(secret: str) -> bytes:
    cleaned = re.sub(r"[\s-]+", "", str(secret or "")).upper()
    if not cleaned:
        raise ValidationError("TOTP secret is required.")
    pad_len = (-len(cleaned)) % 8
    padded = cleaned + ("=" * pad_len)
    try:
        return base64.b32decode(padded, casefold=True)
    except Exception as exc:
        raise ValidationError("Invalid TOTP secret.") from exc


def build_otpauth_uri(username: str, secret: str, issuer: str = "WorkCurriculum") -> str:
    label = urllib.parse.quote(f"{issuer}:{username}", safe=":")
    params = urllib.parse.urlencode(
        {
            "secret": secret,
            "issuer": issuer,
            "algorithm": "SHA1",
            "digits": "6",
            "period": "30",
        }
    )
    return f"otpauth://totp/{label}?{params}"


def compute_totp_code(secret: str, step: int, digits: int = 6) -> str:
    key = _decode_base32_secret(secret)
    msg = struct.pack(">Q", int(step))
    digest = hmac.new(key, msg, hashlib.sha1).digest()
    offset = digest[-1] & 0x0F
    binary = struct.unpack(">I", digest[offset : offset + 4])[0] & 0x7FFFFFFF
    return str(binary % (10**digits)).zfill(digits)


def verify_totp_code(
    secret: str,
    code: str,
    last_used_step: Optional[int] = None,
    now: Optional[float] = None,
    window: int = 1,
) -> Optional[int]:
    """Verify a 6-digit TOTP code with ±1 step tolerance and replay rejection."""
    if not isinstance(code, str):
        return None
    cleaned = re.sub(r"[\s-]+", "", code.strip())
    if not TOTP_CODE_RE.match(cleaned):
        return None
    try:
        _decode_base32_secret(secret)
    except ValidationError:
        return None
    ts = now if now is not None else _TOTP_CLOCK()
    current_step = int(ts // 30)
    for offset in range(-window, window + 1):
        step = current_step + offset
        if step < 0:
            continue
        if last_used_step is not None and step <= int(last_used_step):
            continue
        expected = compute_totp_code(secret, step)
        if hmac.compare_digest(cleaned, expected):
            return step
    return None


def _normalize_recovery_code(raw: str) -> str:
    return re.sub(r"[\s-]+", "", str(raw or "")).upper()


def _hash_recovery_code(normalized_code: str) -> str:
    salt = secrets.token_bytes(16)
    digest = hashlib.sha256(salt + normalized_code.encode("utf-8")).hexdigest()
    return f"sha256${salt.hex()}${digest}"


def generate_recovery_codes(count: int = 10) -> Tuple[List[str], List[str]]:
    """Return (plaintext_codes, hashed_codes)."""
    plaintext: List[str] = []
    hashed: List[str] = []
    for _ in range(count):
        raw = "".join(secrets.choice(_RECOVERY_ALPHABET) for _ in range(10))
        formatted = f"{raw[:5]}-{raw[5:]}"
        plaintext.append(formatted)
        hashed.append(_hash_recovery_code(raw))
    return plaintext, hashed


def consume_recovery_code(raw_code: str, stored_hashes: List[str]) -> Tuple[bool, List[str]]:
    normalized = _normalize_recovery_code(raw_code)
    if len(normalized) < 8:
        return False, list(stored_hashes)
    for idx, entry in enumerate(stored_hashes):
        parts = str(entry).split("$")
        if len(parts) != 3 or parts[0] != "sha256":
            continue
        try:
            salt = bytes.fromhex(parts[1])
        except ValueError:
            continue
        computed = hashlib.sha256(salt + normalized.encode("utf-8")).hexdigest()
        if hmac.compare_digest(computed, parts[2]):
            remaining = [h for i, h in enumerate(stored_hashes) if i != idx]
            return True, remaining
    return False, list(stored_hashes)


# ---------------------------------------------------------------------------
# First-run setup token bootstrap
# ---------------------------------------------------------------------------


def _hash_setup_token(raw_token: str) -> str:
    return hashlib.sha256(raw_token.encode("utf-8")).hexdigest()


def ensure_setup_token(conn: sqlite3.Connection, print_banner: bool = True) -> Optional[str]:
    """Generate and persist a one-time setup token when `users` is empty and WC_SETUP_TOKEN is unset."""
    env_token = os.environ.get("WC_SETUP_TOKEN", "").strip()
    if env_token:
        return env_token
    with DB_LOCK:
        user_count = conn.execute("SELECT COUNT(*) FROM users").fetchone()[0]
        if user_count > 0:
            return None
        row = conn.execute(
            "SELECT value FROM app_meta WHERE key = ?", (SETUP_TOKEN_META_KEY,)
        ).fetchone()
        if row is not None:
            return None  # Already generated and printed earlier
        raw = secrets.token_urlsafe(24)
        now = utc_now_iso()
        with conn:
            conn.execute(
                """
                INSERT INTO app_meta (key, value, updated_at)
                VALUES (?, ?, ?)
                ON CONFLICT(key) DO UPDATE SET value = excluded.value, updated_at = excluded.updated_at
                """,
                (SETUP_TOKEN_META_KEY, _hash_setup_token(raw), now),
            )
    if print_banner:
        print(
            "\n"
            "========================================================================\n"
            "  WorkCurriculum First-Run Setup Token (valid for initial admin setup):\n"
            f"  {raw}\n"
            "========================================================================\n",
            file=sys.stderr,
            flush=True,
        )
    return raw


def verify_setup_token(conn: sqlite3.Connection, provided: Any) -> bool:
    if not isinstance(provided, str) or not provided.strip():
        return False
    candidate = provided.strip()
    env_token = os.environ.get("WC_SETUP_TOKEN", "").strip()
    if env_token and hmac.compare_digest(candidate, env_token):
        return True
    with DB_LOCK:
        row = conn.execute(
            "SELECT value FROM app_meta WHERE key = ?", (SETUP_TOKEN_META_KEY,)
        ).fetchone()
    if row is None:
        return False
    return hmac.compare_digest(_hash_setup_token(candidate), str(row["value"]))


def bootstrap_super_admin(
    conn: sqlite3.Connection,
    setup_token: Any,
    display_name: Any,
    username: Any,
    password: Any,
    email: Any = None,
    client_ip: Optional[str] = None,
) -> Tuple[Dict[str, Any], str]:
    """Create the initial Super Admin using the one-time setup token and return (user, session_token)."""
    from lc_engine.identity.sessions import create_session
    from lc_engine.org import _initial_celebrations_json, get_user_by_id, validate_display_name, validate_email

    with DB_LOCK:
        if conn.execute("SELECT COUNT(*) FROM users").fetchone()[0] > 0:
            raise ConflictError("Initial admin setup has already been completed.")

    keys = build_throttle_keys(username="bootstrap", client_ip=client_ip)
    armed_cooldown = pre_verify_throttle(conn, keys)

    if not verify_setup_token(conn, setup_token):
        record_security_event(conn, "bootstrap_failed", meta={"reason": "invalid_setup_token"})
        if armed_cooldown > 0:
            raise RateLimitError(
                f"Too many failed setup attempts. Please wait {_format_wait_duration(armed_cooldown)}.",
                retry_after=armed_cooldown,
            )
        raise AuthError("Invalid setup token.")

    clear_account_throttle_keys(conn, keys)
    clean_name = validate_display_name(display_name)
    clean_username = validate_username(username)
    clean_email = validate_email(email)
    clean_password = validate_password(password, has_mfa=False)
    pw_hash = hash_password(clean_password)
    now = utc_now_iso()

    with DB_LOCK:
        if conn.execute("SELECT COUNT(*) FROM users").fetchone()[0] > 0:
            raise ConflictError("Initial admin setup has already been completed.")
        with conn:
            cur = conn.execute(
                """
                INSERT INTO users (
                  display_name, email, job_title, manager_id,
                  is_super_admin, can_author_curricula, mentor_listing_opt_in,
                  celebrations_json, created_at, updated_at
                )
                VALUES (?, ?, '', NULL, 1, 0, 0, ?, ?, ?)
                """,
                (clean_name, clean_email, _initial_celebrations_json(), now, now),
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
                INSERT INTO user_identities (provider, subject, user_id, created_at, last_login_at)
                VALUES ('local', ?, ?, ?, ?)
                """,
                (clean_username.lower(), uid, now, now),
            )
            conn.execute("DELETE FROM app_meta WHERE key = ?", (SETUP_TOKEN_META_KEY,))
            record_security_event(conn, "bootstrap_admin_created", actor_id=uid, subject_id=uid)
        from lc_engine import perf_cache

        perf_cache.bump_org(conn)
        token = create_session(conn, uid, auth_method="local")
        user = get_user_by_id(conn, uid)
    return user, token


def login_with_password(
    conn: sqlite3.Connection,
    username: Any,
    password: Any,
    client_ip: Optional[str] = None,
) -> Dict[str, Any]:
    """Authenticate local username + password with atomic throttling and optional TOTP step."""
    from lc_engine.identity.sessions import create_mfa_challenge, create_session
    from lc_engine.org import get_user_by_id

    if not isinstance(username, str) or not username.strip():
        raise ValidationError("Username is required.")
    if not isinstance(password, str) or not password:
        raise ValidationError("Password is required.")

    clean_user = username.strip()
    mode = get_local_auth_mode()
    keys = build_throttle_keys(username=clean_user, client_ip=client_ip)
    armed_cooldown = pre_verify_throttle(conn, keys)

    with DB_LOCK:
        row = conn.execute(
            """
            SELECT u.*, lc.username, lc.password_hash, lc.totp_enabled_at, lc.must_change
            FROM local_credentials lc
            JOIN users u ON u.id = lc.user_id
            WHERE lc.username = ? COLLATE NOCASE
            """,
            (clean_user,),
        ).fetchone()

    if row is None or row["archived_at"] is not None:
        dummy_password_work()
        record_security_event(conn, "login_failed", meta={"reason": "invalid_credentials"})
        if armed_cooldown > 0:
            raise RateLimitError(
                f"Too many failed sign-in attempts. Please wait {_format_wait_duration(armed_cooldown)}.",
                retry_after=armed_cooldown,
            )
        raise AuthError("Invalid credentials.")

    uid = int(row["id"])
    # Verify password FIRST so policy checks never create a username or Super Admin oracle.
    ok = verify_password(password, str(row["password_hash"]))
    if not ok:
        record_security_event(conn, "login_failed", actor_id=uid, subject_id=uid)
        if armed_cooldown > 0:
            raise RateLimitError(
                f"Too many failed sign-in attempts. Please wait {_format_wait_duration(armed_cooldown)}.",
                retry_after=armed_cooldown,
            )
        raise AuthError("Invalid credentials.")

    # Check WC_LOCAL_AUTH policy (break-glass Super Admin always permitted)
    if mode == "disabled" and int(row["is_super_admin"]) != 1:
        record_security_event(conn, "login_denied_policy", actor_id=uid, subject_id=uid)
        raise ForbiddenError("Local password sign-in is disabled; use your organization's SSO.")
    if mode == "admins-only" and int(row["is_super_admin"]) != 1:
        record_security_event(conn, "login_denied_policy", actor_id=uid, subject_id=uid)
        raise ForbiddenError("Local password sign-in is restricted to Org Admins; use your organization's SSO.")

    clear_account_throttle_keys(conn, keys)

    totp_enabled = bool(row["totp_enabled_at"])
    if totp_enabled:
        mfa_token = create_mfa_challenge(conn, uid)
        return {"mfa_required": True, "mfa_token": mfa_token}

    now = utc_now_iso()
    with DB_LOCK:
        with conn:
            conn.execute(
                "UPDATE user_identities SET last_login_at = ? WHERE provider = 'local' AND user_id = ?",
                (now, uid),
            )
            record_security_event(conn, "login_success", actor_id=uid, subject_id=uid, meta={"method": "local"})
    token = create_session(conn, uid, auth_method="local")
    user = get_user_by_id(conn, uid)
    user["must_change_password"] = bool(row["must_change"])
    return {
        "mfa_required": False,
        "user": user,
        "session_token": token,
        "must_change_password": bool(row["must_change"]),
        "mfa_setup_recommended": bool(user["is_super_admin"] and not user["totp_enabled"]),
    }


class _MfaVerifyFailed(Exception):
    pass


def verify_mfa_challenge(
    conn: sqlite3.Connection,
    mfa_token: Any,
    code: Any,
    client_ip: Optional[str] = None,
) -> Tuple[Dict[str, Any], str]:
    """Verify TOTP or recovery code for an active MFA challenge, returning (user, session_token)."""
    from lc_engine.identity.sessions import (
        _CLOCK as _SESS_CLOCK,
        create_session,
        hash_token,
        peek_mfa_challenge,
    )
    from lc_engine.org import get_user_by_id

    if not isinstance(mfa_token, str) or not mfa_token.strip():
        raise ValidationError("mfa_token is required.")
    if not isinstance(code, str) or not code.strip():
        raise ValidationError("Verification code is required.")

    raw_mfa = mfa_token.strip()
    user_id = peek_mfa_challenge(conn, raw_mfa)
    if user_id is None:
        raise AuthError("MFA challenge expired or invalid.")

    with DB_LOCK:
        cred_pre = conn.execute(
            """
            SELECT lc.username, lc.totp_secret, lc.totp_enabled_at, u.archived_at
            FROM local_credentials lc
            JOIN users u ON u.id = lc.user_id
            WHERE lc.user_id = ?
            """,
            (user_id,),
        ).fetchone()
    if (
        cred_pre is None
        or cred_pre["archived_at"] is not None
        or not cred_pre["totp_secret"]
        or not cred_pre["totp_enabled_at"]
    ):
        raise AuthError("MFA is not enabled on this account.")

    keys = build_throttle_keys(username=f"mfa:{cred_pre['username']}", client_ip=client_ip)
    armed_cooldown = pre_verify_throttle(conn, keys)

    cleaned_code = code.strip()
    now = utc_now_iso()
    token_hash = hash_token(raw_mfa)
    used_recovery = False
    verified_ok = False

    # Atomic read + verify + guarded update + challenge consume inside one DB_LOCK transaction.
    try:
        with DB_LOCK:
            with conn:
                chal_del = conn.execute(
                    "DELETE FROM mfa_challenges WHERE token_hash = ? AND expires_at > ?",
                    (token_hash, _SESS_CLOCK()),
                )
                if int(chal_del.rowcount or 0) == 0:
                    raise AuthError("MFA challenge already used or expired.")

                cred = conn.execute(
                    """
                    SELECT lc.*, u.archived_at
                    FROM local_credentials lc
                    JOIN users u ON u.id = lc.user_id
                    WHERE lc.user_id = ?
                    """,
                    (user_id,),
                ).fetchone()
                if (
                    cred is None
                    or cred["archived_at"] is not None
                    or not cred["totp_secret"]
                    or not cred["totp_enabled_at"]
                ):
                    raise AuthError("MFA is not enabled on this account.")

                matched_step = verify_totp_code(
                    str(cred["totp_secret"]),
                    cleaned_code,
                    last_used_step=cred["totp_last_step"],
                )
                if matched_step is not None:
                    upd = conn.execute(
                        """
                        UPDATE local_credentials
                        SET totp_last_step = ?, updated_at = ?
                        WHERE user_id = ? AND (totp_last_step IS NULL OR totp_last_step < ?)
                        """,
                        (matched_step, now, user_id, matched_step),
                    )
                    verified_ok = int(upd.rowcount or 0) > 0
                else:
                    try:
                        stored_recovery = json.loads(cred["recovery_codes_json"] or "[]")
                        if not isinstance(stored_recovery, list):
                            stored_recovery = []
                    except (TypeError, ValueError):
                        stored_recovery = []
                    ok_rec, remaining_recovery = consume_recovery_code(cleaned_code, stored_recovery)
                    if ok_rec:
                        conn.execute(
                            "UPDATE local_credentials SET recovery_codes_json = ?, updated_at = ? WHERE user_id = ?",
                            (json.dumps(remaining_recovery), now, user_id),
                        )
                        used_recovery = True
                        verified_ok = True

                if not verified_ok:
                    # Roll back the challenge deletion so user can retry on same token while throttled.
                    raise _MfaVerifyFailed()

                conn.execute(
                    "UPDATE user_identities SET last_login_at = ? WHERE provider = 'local' AND user_id = ?",
                    (now, user_id),
                )
                record_security_event(
                    conn,
                    "mfa_recovery_used" if used_recovery else "login_success",
                    actor_id=user_id,
                    subject_id=user_id,
                    meta={"method": "local_mfa"},
                )
    except _MfaVerifyFailed:
        record_security_event(conn, "mfa_failed", actor_id=user_id, subject_id=user_id)
        if armed_cooldown > 0:
            raise RateLimitError(
                f"Too many failed verification attempts. Please wait {_format_wait_duration(armed_cooldown)}.",
                retry_after=armed_cooldown,
            )
        raise AuthError("Invalid verification code.")

    clear_account_throttle_keys(conn, keys)
    session_token = create_session(conn, user_id, auth_method="local")
    user = get_user_by_id(conn, user_id)
    with DB_LOCK:
        mc_row = conn.execute(
            "SELECT must_change FROM local_credentials WHERE user_id = ?", (user_id,)
        ).fetchone()
    user["must_change_password"] = bool(mc_row["must_change"]) if mc_row is not None else False
    return user, session_token


def change_own_password(
    conn: sqlite3.Connection,
    user_id: int,
    current_password: Any,
    new_password: Any,
    keep_session_token: Optional[str] = None,
    client_ip: Optional[str] = None,
) -> None:
    """Update the current user's local password and revoke other sessions & MFA challenges."""
    from lc_engine.identity.sessions import revoke_all_user_sessions

    if not isinstance(current_password, str) or not current_password:
        raise ValidationError("current_password is required.")

    with DB_LOCK:
        cred = conn.execute(
            "SELECT username, password_hash, totp_enabled_at FROM local_credentials WHERE user_id = ?",
            (user_id,),
        ).fetchone()
    if cred is None:
        raise NotFoundError("This account does not have local password credentials.")

    clean_new = validate_password(new_password, has_mfa=bool(cred["totp_enabled_at"]))

    keys = build_throttle_keys(username=f"pwchange:{cred['username']}", client_ip=client_ip)
    armed_cooldown = pre_verify_throttle(conn, keys)

    if not verify_password(current_password, str(cred["password_hash"])):
        record_security_event(conn, "password_change_failed", actor_id=user_id, subject_id=user_id)
        if armed_cooldown > 0:
            raise RateLimitError(
                f"Too many failed attempts. Please wait {_format_wait_duration(armed_cooldown)}.",
                retry_after=armed_cooldown,
            )
        raise AuthError("Current password is incorrect.")

    clear_account_throttle_keys(conn, keys)
    new_hash = hash_password(clean_new)
    now = utc_now_iso()
    with DB_LOCK:
        with conn:
            conn.execute(
                "UPDATE local_credentials SET password_hash = ?, must_change = 0, updated_at = ? WHERE user_id = ?",
                (new_hash, now, user_id),
            )
            clear_throttle_keys(conn, account_throttle_keys(str(cred["username"])))
            record_security_event(conn, "password_changed", actor_id=user_id, subject_id=user_id)
    revoke_all_user_sessions(conn, user_id, except_token=keep_session_token)


def begin_totp_setup(conn: sqlite3.Connection, user_id: int) -> Dict[str, Any]:
    """Generate and bind a new pending TOTP secret + otpauth URI for the user."""
    with DB_LOCK:
        cred = conn.execute(
            "SELECT username, totp_enabled_at FROM local_credentials WHERE user_id = ?",
            (user_id,),
        ).fetchone()
        user_row = conn.execute(
            "SELECT display_name, email FROM users WHERE id = ?", (user_id,)
        ).fetchone()
    if cred is None:
        raise ForbiddenError("TOTP requires local password credentials on this account.")
    if cred["totp_enabled_at"]:
        raise ConflictError("Two-factor authentication is already enabled on this account.")
    secret = generate_totp_secret()
    now = utc_now_iso()
    with DB_LOCK:
        with conn:
            conn.execute(
                "UPDATE local_credentials SET totp_pending_secret = ?, updated_at = ? WHERE user_id = ?",
                (secret, now, user_id),
            )
    account_label = str(cred["username"] or (user_row["email"] if user_row else "") or f"user-{user_id}")
    otpauth_uri = build_otpauth_uri(account_label, secret)
    qr_rows = encode_qr_matrix(otpauth_uri)
    return {
        "totp_enabled": False,
        "secret": secret,
        "otpauth_uri": otpauth_uri,
        "qr_rows": qr_rows,
        "qr_size": len(qr_rows),
    }


def enable_totp(
    conn: sqlite3.Connection,
    user_id: int,
    secret: Any,
    code: Any,
    *,
    keep_session_token: Optional[str] = None,
    client_ip: Optional[str] = None,
) -> List[str]:
    """Verify initial TOTP code, persist secret + 10 hashed recovery codes, return plaintext codes once."""
    from lc_engine.identity.sessions import revoke_all_user_sessions

    if not isinstance(secret, str) or not secret.strip():
        raise ValidationError("TOTP secret is required.")
    if not isinstance(code, str) or not code.strip():
        raise ValidationError("6-digit verification code is required.")

    clean_secret = re.sub(r"[\s-]+", "", secret.strip()).upper()
    decoded_secret = _decode_base32_secret(clean_secret)
    if len(decoded_secret) < MIN_TOTP_SECRET_BYTES:
        raise ValidationError("TOTP secret must be at least 128 bits (16 bytes).")

    with DB_LOCK:
        cred = conn.execute(
            "SELECT user_id, username, totp_enabled_at, totp_pending_secret FROM local_credentials WHERE user_id = ?",
            (user_id,),
        ).fetchone()
    if cred is None:
        raise ForbiddenError("TOTP requires local password credentials on this account.")
    if cred["totp_enabled_at"]:
        raise ConflictError(
            "Two-factor authentication is already enabled. Disable it first before enrolling a new authenticator."
        )
    pending = str(cred["totp_pending_secret"] or "").strip().upper()
    if pending and not hmac.compare_digest(clean_secret, pending):
        raise ValidationError("TOTP secret does not match your active setup session. Restart 2FA setup.")

    keys = build_throttle_keys(username=f"totp_setup:{cred['username']}", client_ip=client_ip)
    armed_cooldown = pre_verify_throttle(conn, keys)

    matched_step = verify_totp_code(clean_secret, code.strip())
    if matched_step is None:
        if armed_cooldown > 0:
            raise RateLimitError(
                f"Too many failed verification attempts. Please wait {_format_wait_duration(armed_cooldown)}.",
                retry_after=armed_cooldown,
            )
        raise ValidationError("Invalid 6-digit verification code for that authenticator key.")

    clear_account_throttle_keys(conn, keys)
    plaintext_codes, hashed_codes = generate_recovery_codes(10)
    now = utc_now_iso()
    with DB_LOCK:
        with conn:
            upd = conn.execute(
                """
                UPDATE local_credentials
                SET totp_secret = ?, totp_pending_secret = NULL, totp_enabled_at = ?, totp_last_step = ?,
                    recovery_codes_json = ?, updated_at = ?
                WHERE user_id = ? AND totp_enabled_at IS NULL
                """,
                (clean_secret, now, matched_step, json.dumps(hashed_codes), now, user_id),
            )
            if int(upd.rowcount or 0) == 0:
                raise ConflictError("Two-factor authentication is already enabled.")
            record_security_event(conn, "totp_enabled", actor_id=user_id, subject_id=user_id)
    revoke_all_user_sessions(conn, user_id, except_token=keep_session_token)
    return plaintext_codes


def disable_totp(
    conn: sqlite3.Connection,
    user_id: int,
    password: Any,
    code: Any,
    *,
    client_ip: Optional[str] = None,
) -> None:
    """Disable TOTP after verifying password + current TOTP/recovery code (blocked for Super Admins with local credentials when policy requires MFA)."""
    if not isinstance(password, str) or not password:
        raise ValidationError("password is required.")
    if not isinstance(code, str) or not code.strip():
        raise ValidationError("code is required.")

    with DB_LOCK:
        row = conn.execute(
            """
            SELECT u.is_super_admin, lc.username, lc.password_hash, lc.totp_secret, lc.totp_enabled_at,
                   lc.totp_last_step, lc.recovery_codes_json
            FROM users u
            JOIN local_credentials lc ON lc.user_id = u.id
            WHERE u.id = ?
            """,
            (user_id,),
        ).fetchone()
    if row is None or not row["totp_enabled_at"] or not row["totp_secret"]:
        raise NotFoundError("TOTP is not currently enabled.")

    if int(row["is_super_admin"]) == 1 and is_admin_mfa_required():
        raise ForbiddenError("Two-factor authentication is required for Org Admin accounts with a local password.")

    keys = build_throttle_keys(username=f"totp_disable:{row['username']}", client_ip=client_ip)
    armed_cooldown = pre_verify_throttle(conn, keys)

    if not verify_password(password, str(row["password_hash"])):
        if armed_cooldown > 0:
            raise RateLimitError(
                f"Too many failed attempts. Please wait {_format_wait_duration(armed_cooldown)}.",
                retry_after=armed_cooldown,
            )
        raise AuthError("Incorrect password.")

    matched_step = verify_totp_code(
        str(row["totp_secret"]), code.strip(), last_used_step=row["totp_last_step"]
    )
    if matched_step is None:
        try:
            stored_recovery = json.loads(row["recovery_codes_json"] or "[]")
        except (TypeError, ValueError):
            stored_recovery = []
        ok_rec, _ = consume_recovery_code(code.strip(), stored_recovery if isinstance(stored_recovery, list) else [])
        if not ok_rec:
            if armed_cooldown > 0:
                raise RateLimitError(
                    f"Too many failed verification attempts. Please wait {_format_wait_duration(armed_cooldown)}.",
                    retry_after=armed_cooldown,
                )
            raise AuthError("Invalid verification code.")

    clear_account_throttle_keys(conn, keys)
    now = utc_now_iso()
    with DB_LOCK:
        with conn:
            conn.execute(
                """
                UPDATE local_credentials
                SET totp_secret = NULL, totp_pending_secret = NULL, totp_enabled_at = NULL,
                    totp_last_step = NULL, recovery_codes_json = NULL, updated_at = ?
                WHERE user_id = ?
                """,
                (now, user_id),
            )
            record_security_event(conn, "totp_disabled", actor_id=user_id, subject_id=user_id)
