"""Single-tenant Microsoft Entra ID OIDC (Authorization Code + PKCE, OIDC Core §3.1.3.7 TLS validation)."""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import secrets
import sqlite3
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any, Callable, Dict, Optional, Tuple

from lc_engine.audit_log import record_security_event
from lc_engine.db import DB_LOCK, utc_now_iso
from lc_engine.errors import AuthError, ValidationError

OIDC_STATE_TTL_SECONDS = 600
CLOCK_SKEW_SECONDS = 300

_CLOCK: Callable[[], float] = time.time


def _read_secret_value(env_val: str, env_file: str) -> str:
    direct = os.environ.get(env_val, "").strip()
    if direct:
        return direct
    fpath = os.environ.get(env_file, "").strip()
    if fpath:
        try:
            return Path(fpath).read_text(encoding="utf-8").strip()
        except OSError:
            return ""
    return ""


def get_oidc_config() -> Dict[str, str]:
    tenant_id = os.environ.get("WC_OIDC_TENANT_ID", "").strip()
    client_id = os.environ.get("WC_OIDC_CLIENT_ID", "").strip()
    client_secret = _read_secret_value("WC_OIDC_CLIENT_SECRET", "WC_OIDC_CLIENT_SECRET_FILE")
    public_origin = os.environ.get("WC_PUBLIC_ORIGIN", "").strip().rstrip("/")
    return {
        "tenant_id": tenant_id,
        "client_id": client_id,
        "client_secret": client_secret,
        "public_origin": public_origin,
    }


def is_oidc_enabled() -> bool:
    cfg = get_oidc_config()
    return bool(cfg["tenant_id"] and cfg["client_id"] and cfg["client_secret"])


def _pkce_challenge_s256(verifier: str) -> str:
    digest = hashlib.sha256(verifier.encode("ascii")).digest()
    return base64.urlsafe_b64encode(digest).rstrip(b"=").decode("ascii")


def _b64url_decode_json(segment: str) -> Dict[str, Any]:
    pad = "=" * ((-len(segment)) % 4)
    try:
        raw = base64.urlsafe_b64decode(segment + pad)
        data = json.loads(raw.decode("utf-8"))
    except Exception as exc:
        raise AuthError("Invalid ID token payload.") from exc
    if not isinstance(data, dict):
        raise AuthError("Invalid ID token claims object.")
    return data


def decode_and_validate_id_token(
    id_token: str,
    tenant_id: str,
    client_id: str,
    expected_nonce: str,
    now: Optional[float] = None,
) -> Dict[str, Any]:
    """Validate Entra v2.0 ID token claims per OIDC Core §3.1.3.7 (direct TLS token endpoint)."""
    if not isinstance(id_token, str) or id_token.count(".") != 2:
        raise AuthError("Malformed ID token.")
    _, payload_seg, _ = id_token.split(".", 2)
    claims = _b64url_decode_json(payload_seg)

    expected_iss = f"https://login.microsoftonline.com/{tenant_id}/v2.0"
    if str(claims.get("iss") or "") != expected_iss:
        raise AuthError("ID token issuer mismatch.")

    aud = claims.get("aud")
    if isinstance(aud, list):
        if client_id not in aud:
            raise AuthError("ID token audience mismatch.")
    elif str(aud or "") != client_id:
        raise AuthError("ID token audience mismatch.")

    if str(claims.get("tid") or "") != tenant_id:
        raise AuthError("ID token tenant mismatch.")

    ts = now if now is not None else _CLOCK()
    try:
        exp = float(claims["exp"])
    except (KeyError, TypeError, ValueError) as exc:
        raise AuthError("ID token missing exp claim.") from exc
    if ts > exp + CLOCK_SKEW_SECONDS:
        raise AuthError("ID token has expired.")

    if "nbf" in claims and claims["nbf"] is not None:
        try:
            nbf = float(claims["nbf"])
        except (TypeError, ValueError) as exc:
            raise AuthError("ID token invalid nbf claim.") from exc
        if ts + CLOCK_SKEW_SECONDS < nbf:
            raise AuthError("ID token is not yet valid.")

    token_nonce = str(claims.get("nonce") or "")
    if not token_nonce or not hmac.compare_digest(token_nonce, expected_nonce):
        raise AuthError("ID token nonce mismatch.")

    oid = str(claims.get("oid") or "").strip()
    if not oid:
        raise AuthError("ID token missing immutable oid claim.")

    return claims


def start_oidc_login(conn: sqlite3.Connection, redirect_uri: str) -> str:
    """Create PKCE/state/nonce row and return the Entra authorize redirect URL."""
    cfg = get_oidc_config()
    if not (cfg["tenant_id"] and cfg["client_id"] and cfg["client_secret"]):
        raise ValidationError("Microsoft Entra OIDC is not configured.")

    state = secrets.token_urlsafe(24)
    nonce = secrets.token_urlsafe(24)
    verifier = secrets.token_urlsafe(48)
    challenge = _pkce_challenge_s256(verifier)
    now = _CLOCK()

    with DB_LOCK:
        with conn:
            conn.execute("DELETE FROM oidc_auth_states WHERE expires_at <= ?", (now,))
            conn.execute(
                """
                INSERT INTO oidc_auth_states (state, nonce, code_verifier, created_at, expires_at)
                VALUES (?, ?, ?, ?, ?)
                """,
                (state, nonce, verifier, now, now + OIDC_STATE_TTL_SECONDS),
            )

    params = urllib.parse.urlencode(
        {
            "client_id": cfg["client_id"],
            "response_type": "code",
            "redirect_uri": redirect_uri,
            "response_mode": "query",
            "scope": "openid profile email",
            "state": state,
            "nonce": nonce,
            "code_challenge": challenge,
            "code_challenge_method": "S256",
        }
    )
    return f"https://login.microsoftonline.com/{cfg['tenant_id']}/oauth2/v2.0/authorize?{params}"


def _default_token_fetcher(token_url: str, form_data: Dict[str, str]) -> Dict[str, Any]:
    encoded = urllib.parse.urlencode(form_data).encode("utf-8")
    req = urllib.request.Request(
        token_url,
        data=encoded,
        headers={"Content-Type": "application/x-www-form-urlencoded", "Accept": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=15) as resp:
            raw = resp.read().decode("utf-8")
    except urllib.error.HTTPError as exc:
        raise AuthError(f"OIDC token exchange failed with status {exc.code}.") from exc
    except urllib.error.URLError as exc:
        raise AuthError(f"OIDC token endpoint unreachable: {exc.reason}") from exc
    try:
        data = json.loads(raw)
    except ValueError as exc:
        raise AuthError("Invalid JSON from OIDC token endpoint.") from exc
    if not isinstance(data, dict) or not data.get("id_token"):
        raise AuthError("OIDC token response did not contain an id_token.")
    return data


def complete_oidc_callback(
    conn: sqlite3.Connection,
    code: str,
    state: str,
    redirect_uri: str,
    token_fetcher: Optional[Callable[[str, Dict[str, str]], Dict[str, Any]]] = None,
) -> Tuple[Dict[str, Any], str]:
    """Exchange OIDC code, validate claims, resolve/link immutable (tid:oid), and issue session."""
    from lc_engine.identity.sessions import create_session
    from lc_engine.org import get_user_by_id

    cfg = get_oidc_config()
    if not (cfg["tenant_id"] and cfg["client_id"] and cfg["client_secret"]):
        raise ValidationError("Microsoft Entra OIDC is not configured.")
    if not code or not state:
        raise AuthError("Missing OIDC code or state.")

    now = _CLOCK()
    with DB_LOCK:
        row = conn.execute(
            "SELECT nonce, code_verifier, expires_at FROM oidc_auth_states WHERE state = ?",
            (state,),
        ).fetchone()
        if row is not None:
            with conn:
                conn.execute("DELETE FROM oidc_auth_states WHERE state = ?", (state,))
    if row is None or float(row["expires_at"]) <= now:
        raise AuthError("Invalid or expired OIDC state.")

    fetcher = token_fetcher or _default_token_fetcher
    token_url = f"https://login.microsoftonline.com/{cfg['tenant_id']}/oauth2/v2.0/token"
    token_payload = fetcher(
        token_url,
        {
            "client_id": cfg["client_id"],
            "client_secret": cfg["client_secret"],
            "grant_type": "authorization_code",
            "code": code,
            "redirect_uri": redirect_uri,
            "code_verifier": str(row["code_verifier"]),
        },
    )

    claims = decode_and_validate_id_token(
        str(token_payload.get("id_token") or ""),
        tenant_id=cfg["tenant_id"],
        client_id=cfg["client_id"],
        expected_nonce=str(row["nonce"]),
        now=now,
    )
    subject = f"{cfg['tenant_id']}:{claims['oid']}"
    now_iso = utc_now_iso()

    with DB_LOCK:
        ident = conn.execute(
            "SELECT user_id FROM user_identities WHERE provider = 'entra' AND subject = ?",
            (subject,),
        ).fetchone()
        if ident is not None:
            uid = int(ident["user_id"])
            u_row = conn.execute(
                "SELECT id, archived_at FROM users WHERE id = ?", (uid,)
            ).fetchone()
            if u_row is None or u_row["archived_at"] is not None:
                record_security_event(conn, "oidc_login_denied_archived", subject_id=uid)
                raise AuthError("Account is archived or unavailable.")
            with conn:
                conn.execute(
                    "UPDATE user_identities SET last_login_at = ? WHERE provider = 'entra' AND subject = ?",
                    (now_iso, subject),
                )
                record_security_event(
                    conn, "login_success", actor_id=uid, subject_id=uid, meta={"method": "entra"}
                )
        else:
            # First-time SSO login: match pre-created active user by email (once within single tenant), then pin (tid, oid) forever.
            email_claim = str(
                claims.get("email") or claims.get("preferred_username") or ""
            ).strip()
            if not email_claim:
                record_security_event(conn, "oidc_login_denied_no_email")
                raise AuthError("Microsoft account did not provide an email claim.")
            matches = conn.execute(
                "SELECT id FROM users WHERE email = ? COLLATE NOCASE AND archived_at IS NULL",
                (email_claim,),
            ).fetchall()
            if len(matches) != 1:
                record_security_event(conn, "oidc_login_denied_unprovisioned")
                raise AuthError("No matching active account is provisioned for this Microsoft email.")
            uid = int(matches[0]["id"])
            # Ensure this user isn't already linked to a different Entra subject
            existing_entra = conn.execute(
                "SELECT subject FROM user_identities WHERE provider = 'entra' AND user_id = ?",
                (uid,),
            ).fetchone()
            if existing_entra is not None:
                record_security_event(conn, "oidc_login_denied_subject_conflict", subject_id=uid)
                raise AuthError("Account is already bound to a different Microsoft identity.")
            with conn:
                conn.execute(
                    """
                    INSERT INTO user_identities (provider, subject, user_id, created_at, last_login_at)
                    VALUES ('entra', ?, ?, ?, ?)
                    """,
                    (subject, uid, now_iso, now_iso),
                )
                record_security_event(
                    conn, "oidc_identity_linked", actor_id=uid, subject_id=uid
                )
                record_security_event(
                    conn, "login_success", actor_id=uid, subject_id=uid, meta={"method": "entra"}
                )

    session_token = create_session(conn, uid, auth_method="entra")
    return get_user_by_id(conn, uid), session_token
