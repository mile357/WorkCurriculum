"""Atomic SQLite-backed pre-verify auth throttling (per account + per client IP)."""

from __future__ import annotations

import math
import os
import sqlite3
import time
from typing import Callable, Dict, Iterable, List, Optional

from lc_engine.db import DB_LOCK
from lc_engine.errors import RateLimitError

THROTTLE_MAX_ATTEMPTS = 5
THROTTLE_COOLDOWN_STEP_SECONDS = 60
THROTTLE_MAX_STRIKES = 10  # caps cooldown at 600s (10 minutes)

# Injectable clock for deterministic unit tests.
_CLOCK: Callable[[], float] = time.time


def _format_wait_duration(seconds: int) -> str:
    sec = max(1, int(seconds))
    if sec >= 60:
        mins = sec // 60
        rem = sec % 60
        if rem == 0:
            return f"{mins} minute" if mins == 1 else f"{mins} minutes"
        return f"{mins}m {rem}s"
    return f"{sec} second" if sec == 1 else f"{sec} seconds"


def trust_proxy_enabled() -> bool:
    return os.environ.get("TRUST_PROXY", "").strip().lower() in ("1", "true", "yes", "on")


def extract_client_ip(headers: Optional[Dict[str, str]] = None, remote_addr: Optional[str] = None) -> str:
    """Resolve client IP, trusting X-Forwarded-For only when TRUST_PROXY=1.

    Combines all matching X-Forwarded-For headers (case-insensitively) and reads the
    rightmost entry appended by the trusted reverse proxy so an attacker cannot spoof
    an arbitrary leftmost IP or send a lowercase duplicate header to bypass throttling.
    """
    if trust_proxy_enabled() and headers:
        xff_parts: List[str] = []
        for k, v in headers.items():
            if k.lower() == "x-forwarded-for" and v:
                xff_parts.append(str(v))
        if xff_parts:
            combined = ", ".join(xff_parts)
            rightmost = combined.rsplit(",", 1)[-1].strip()
            if rightmost:
                return rightmost[:64]
    if remote_addr:
        return str(remote_addr).strip()[:64]
    return ""


def account_throttle_keys(username: Optional[str]) -> List[str]:
    """Return all account-scoped throttle keys (login, MFA, password/TOTP) for cleanup."""
    if not username or not str(username).strip():
        return []
    u = str(username).strip().lower()
    return [
        f"acct:{u}",
        f"acct:mfa:{u}",
        f"acct:pwchange:{u}",
        f"acct:totp_setup:{u}",
        f"acct:totp_disable:{u}",
        f"mfa:{u}",  # legacy cleanup
    ]


def build_throttle_keys(username: Optional[str] = None, client_ip: Optional[str] = None) -> List[str]:
    keys: List[str] = []
    if username and str(username).strip():
        keys.append(f"acct:{str(username).strip().lower()}")
    if client_ip and str(client_ip).strip():
        keys.append(f"ip:{str(client_ip).strip()}")
    return keys


def clear_account_throttle_keys(conn: sqlite3.Connection, keys: Iterable[str]) -> None:
    """Clear account-scoped throttle keys on success and undo the speculative +1 pre-increment on ip:* keys.

    Because `pre_verify_throttle` increments both `acct:*` and `ip:*` before credential verification,
    undoing only the single speculative +1 on `ip:*` keeps prior failed-login counts intact against
    horizontal password spraying while ensuring legitimate logins behind a shared NAT never accumulate
    false lockouts.
    """
    acct_keys = [k for k in keys if k and not str(k).startswith("ip:")]
    ip_keys = list(dict.fromkeys(k for k in keys if k and str(k).startswith("ip:")))
    if not acct_keys and not ip_keys:
        return
    with DB_LOCK:
        with conn:
            if acct_keys:
                placeholders = ",".join("?" for _ in acct_keys)
                conn.execute(
                    f"DELETE FROM auth_throttle WHERE key IN ({placeholders})",
                    tuple(acct_keys),
                )
            for ip_key in ip_keys:
                conn.execute(
                    """
                    UPDATE auth_throttle
                       SET failures = MAX(0, failures - 1),
                           locked_until = 0
                     WHERE key = ?
                    """,
                    (ip_key,),
                )
                conn.execute(
                    "DELETE FROM auth_throttle WHERE key = ? AND failures <= 0",
                    (ip_key,),
                )


def reset_auth_throttle(conn: Optional[sqlite3.Connection] = None) -> None:
    """Clear persisted auth throttle state (intended for tests)."""
    if conn is None:
        return
    with DB_LOCK:
        with conn:
            conn.execute("DELETE FROM auth_throttle")


def clear_throttle_keys(conn: sqlite3.Connection, keys: Iterable[str]) -> None:
    clean = [k for k in keys if k]
    if not clean:
        return
    placeholders = ",".join("?" for _ in clean)
    with DB_LOCK:
        with conn:
            conn.execute(f"DELETE FROM auth_throttle WHERE key IN ({placeholders})", tuple(clean))


def pre_verify_throttle(conn: sqlite3.Connection, keys: Iterable[str]) -> int:
    """Atomically check lockout and increment failure counters BEFORE verifying credentials.

    Returns the armed cooldown seconds (>= 1) if this attempt just crossed a multiple of
    `THROTTLE_MAX_ATTEMPTS`, or `0` otherwise. If credential verification succeeds, the
    caller MUST invoke `clear_throttle_keys(conn, keys)`. If verification fails and
    `armed_cooldown > 0`, the caller raises `RateLimitError(..., retry_after=armed_cooldown)`.
    """
    clean = list(dict.fromkeys(k for k in keys if k))
    if not clean:
        return 0
    now = _CLOCK()
    max_wait = THROTTLE_MAX_STRIKES * THROTTLE_COOLDOWN_STEP_SECONDS
    placeholders = ",".join("?" for _ in clean)

    with DB_LOCK:
        rows = conn.execute(
            f"SELECT key, failures, locked_until FROM auth_throttle WHERE key IN ({placeholders})",
            tuple(clean),
        ).fetchall()
        max_locked_until = 0.0
        for r in rows:
            lu = float(r["locked_until"] or 0.0)
            if lu > max_locked_until:
                max_locked_until = lu
        if now < max_locked_until:
            remaining = min(max(1, int(math.ceil(max_locked_until - now))), max_wait)
            raise RateLimitError(
                f"Too many failed sign-in attempts. Please wait {_format_wait_duration(remaining)}.",
                retry_after=remaining,
            )

        armed_cooldown = 0
        with conn:
            for key in clean:
                row = conn.execute(
                    """
                    INSERT INTO auth_throttle (key, failures, locked_until)
                    VALUES (?, 1, 0)
                    ON CONFLICT(key) DO UPDATE SET
                      failures = auth_throttle.failures + 1,
                      locked_until = CASE
                        WHEN (auth_throttle.failures + 1) % ? = 0 THEN
                          ? + MIN((auth_throttle.failures + 1) / ?, ?) * ?
                        ELSE auth_throttle.locked_until
                      END
                    RETURNING failures, locked_until
                    """,
                    (
                        key,
                        THROTTLE_MAX_ATTEMPTS,
                        now,
                        THROTTLE_MAX_ATTEMPTS,
                        THROTTLE_MAX_STRIKES,
                        THROTTLE_COOLDOWN_STEP_SECONDS,
                    ),
                ).fetchone()
                if row is not None:
                    failures = int(row["failures"])
                    if failures % THROTTLE_MAX_ATTEMPTS == 0:
                        strikes = min(failures // THROTTLE_MAX_ATTEMPTS, THROTTLE_MAX_STRIKES)
                        armed_cooldown = max(armed_cooldown, strikes * THROTTLE_COOLDOWN_STEP_SECONDS)
    return armed_cooldown
