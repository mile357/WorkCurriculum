"""Multi-provider OpenID Connect SSO (Microsoft Entra ID, Google Workspace, Generic OIDC).

All providers use Authorization Code + PKCE (`S256`), bind `state` to the initiating
`provider` to prevent cross-provider mix-up attacks, validate ID token claims over the
direct TLS token endpoint (OIDC Core §3.1.3.7), and pin immutable `(provider, subject)`
identities to pre-provisioned active accounts (zero self-signup).
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import math
import os
import re
import secrets
import sqlite3
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

from lc_engine.audit_log import record_security_event
from lc_engine.db import DB_LOCK, utc_now_iso
from lc_engine.errors import AuthError, ValidationError

OIDC_STATE_TTL_SECONDS = 600
CLOCK_SKEW_SECONDS = 300

SUPPORTED_OIDC_PROVIDERS: Tuple[str, ...] = ("entra", "google", "oidc")
GOOGLE_AUTHORIZE_URL = "https://accounts.google.com/o/oauth2/v2/auth"
GOOGLE_TOKEN_URL = "https://oauth2.googleapis.com/token"
GOOGLE_VALID_ISSUERS = ("https://accounts.google.com", "accounts.google.com")

_CONTROL_CHARS_RE = re.compile(r"[\x00-\x1f\x7f]")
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


def _is_valid_https_url(url: str) -> bool:
    if not url or _CONTROL_CHARS_RE.search(url) or any(ch.isspace() for ch in url):
        return False
    try:
        parsed = urllib.parse.urlparse(url)
    except ValueError:
        return False
    return (
        parsed.scheme == "https"
        and bool(parsed.netloc)
        and bool(parsed.hostname)
        and parsed.username is None
        and parsed.password is None
    )


def _normalize_provider(provider: Optional[str]) -> str:
    slug = str(provider or "entra").strip().lower()
    if slug not in SUPPORTED_OIDC_PROVIDERS:
        raise ValidationError(f"Unsupported SSO provider '{slug}'.")
    return slug


def _parse_hosted_domains(raw: str) -> Tuple[str, ...]:
    parts = [p.strip().lower().rstrip(".") for p in raw.split(",") if p.strip()]
    return tuple(dict.fromkeys(parts))


def get_oidc_config(provider: str = "entra") -> Dict[str, Any]:
    """Return provider-specific OIDC configuration from environment / secret files."""
    slug = _normalize_provider(provider)
    public_origin = os.environ.get("WC_PUBLIC_ORIGIN", "").strip().rstrip("/")

    if slug == "entra":
        tenant_id = os.environ.get("WC_OIDC_TENANT_ID", "").strip()
        client_id = os.environ.get("WC_OIDC_CLIENT_ID", "").strip()
        client_secret = _read_secret_value("WC_OIDC_CLIENT_SECRET", "WC_OIDC_CLIENT_SECRET_FILE")
        label = os.environ.get("WC_OIDC_LABEL", "").strip() or "Microsoft"
        return {
            "provider": "entra",
            "label": label,
            "tenant_id": tenant_id,
            "client_id": client_id,
            "client_secret": client_secret,
            "public_origin": public_origin,
            "authorize_url": (
                f"https://login.microsoftonline.com/{tenant_id}/oauth2/v2.0/authorize"
                if tenant_id
                else ""
            ),
            "token_url": (
                f"https://login.microsoftonline.com/{tenant_id}/oauth2/v2.0/token"
                if tenant_id
                else ""
            ),
            "issuer": (
                f"https://login.microsoftonline.com/{tenant_id}/v2.0" if tenant_id else ""
            ),
            "scopes": "openid profile email",
        }

    if slug == "google":
        client_id = os.environ.get("WC_GOOGLE_CLIENT_ID", "").strip()
        client_secret = _read_secret_value("WC_GOOGLE_CLIENT_SECRET", "WC_GOOGLE_CLIENT_SECRET_FILE")
        hosted_domains = _parse_hosted_domains(os.environ.get("WC_GOOGLE_HOSTED_DOMAIN", ""))
        label = os.environ.get("WC_GOOGLE_LABEL", "").strip() or "Google"
        return {
            "provider": "google",
            "label": label,
            "client_id": client_id,
            "client_secret": client_secret,
            "hosted_domains": hosted_domains,
            "public_origin": public_origin,
            "authorize_url": GOOGLE_AUTHORIZE_URL,
            "token_url": GOOGLE_TOKEN_URL,
            "issuer": "https://accounts.google.com",
            "scopes": "openid profile email",
        }

    # Generic OIDC (Okta, Keycloak, Authentik, Auth0, Ping, etc.)
    client_id = os.environ.get("WC_GENERIC_OIDC_CLIENT_ID", "").strip()
    client_secret = _read_secret_value(
        "WC_GENERIC_OIDC_CLIENT_SECRET", "WC_GENERIC_OIDC_CLIENT_SECRET_FILE"
    )
    issuer = os.environ.get("WC_GENERIC_OIDC_ISSUER", "").strip().rstrip("/")
    authorize_url = os.environ.get("WC_GENERIC_OIDC_AUTHORIZE_URL", "").strip()
    token_url = os.environ.get("WC_GENERIC_OIDC_TOKEN_URL", "").strip()
    label = os.environ.get("WC_GENERIC_OIDC_LABEL", "").strip() or "SSO"
    scopes = os.environ.get("WC_GENERIC_OIDC_SCOPES", "").strip() or "openid profile email"
    return {
        "provider": "oidc",
        "label": label,
        "client_id": client_id,
        "client_secret": client_secret,
        "issuer": issuer,
        "authorize_url": authorize_url,
        "token_url": token_url,
        "scopes": scopes,
        "public_origin": public_origin,
    }


def is_provider_configured(provider: str) -> bool:
    """Return True iff the given OIDC provider has a valid, complete configuration."""
    cfg = get_oidc_config(provider)
    slug = cfg["provider"]
    if slug == "entra":
        return bool(cfg["tenant_id"] and cfg["client_id"] and cfg["client_secret"])
    if slug == "google":
        return bool(cfg["client_id"] and cfg["client_secret"])
    return bool(
        cfg["client_id"]
        and cfg["client_secret"]
        and _is_valid_https_url(cfg["issuer"])
        and _is_valid_https_url(cfg["authorize_url"])
        and _is_valid_https_url(cfg["token_url"])
    )


def list_enabled_oidc_providers() -> List[Dict[str, str]]:
    """Return public login metadata for every configured OIDC provider (zero secrets/PII)."""
    enabled: List[Dict[str, str]] = []
    for slug in SUPPORTED_OIDC_PROVIDERS:
        if is_provider_configured(slug):
            cfg = get_oidc_config(slug)
            enabled.append(
                {
                    "id": slug,
                    "label": str(cfg["label"]),
                    "login_url": f"/api/auth/oidc/{slug}/login",
                }
            )
    return enabled


def is_oidc_enabled(provider: Optional[str] = None) -> bool:
    """Return True if the specified provider (or ANY OIDC provider when omitted) is configured."""
    if provider is not None:
        return is_provider_configured(provider)
    return any(is_provider_configured(slug) for slug in SUPPORTED_OIDC_PROVIDERS)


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


def _validate_common_id_token_claims(
    id_token: str,
    client_id: str,
    expected_nonce: str,
    now: Optional[float] = None,
) -> Dict[str, Any]:
    if not isinstance(id_token, str) or id_token.count(".") != 2:
        raise AuthError("Malformed ID token.")
    _, payload_seg, _ = id_token.split(".", 2)
    claims = _b64url_decode_json(payload_seg)

    aud = claims.get("aud")
    if isinstance(aud, list):
        if client_id not in aud:
            raise AuthError("ID token audience mismatch.")
        if len(aud) > 1 and str(claims.get("azp") or "") != client_id:
            raise AuthError("ID token authorized party mismatch.")
    elif str(aud or "") != client_id:
        raise AuthError("ID token audience mismatch.")
    if "azp" in claims and claims["azp"] is not None and str(claims["azp"]) != client_id:
        raise AuthError("ID token authorized party mismatch.")

    ts = now if now is not None else _CLOCK()
    try:
        exp = float(claims["exp"])
    except (KeyError, TypeError, ValueError) as exc:
        raise AuthError("ID token missing exp claim.") from exc
    if not math.isfinite(exp):
        raise AuthError("ID token invalid exp claim.")
    if ts > exp + CLOCK_SKEW_SECONDS:
        raise AuthError("ID token has expired.")

    if "nbf" in claims and claims["nbf"] is not None:
        try:
            nbf = float(claims["nbf"])
        except (TypeError, ValueError) as exc:
            raise AuthError("ID token invalid nbf claim.") from exc
        if not math.isfinite(nbf):
            raise AuthError("ID token invalid nbf claim.")
        if ts + CLOCK_SKEW_SECONDS < nbf:
            raise AuthError("ID token is not yet valid.")

    token_nonce = str(claims.get("nonce") or "")
    if not token_nonce or not hmac.compare_digest(token_nonce, expected_nonce):
        raise AuthError("ID token nonce mismatch.")

    return claims


def decode_and_validate_id_token(
    id_token: str,
    tenant_id: str,
    client_id: str,
    expected_nonce: str,
    now: Optional[float] = None,
) -> Dict[str, Any]:
    """Validate Microsoft Entra v2.0 ID token claims per OIDC Core §3.1.3.7."""
    claims = _validate_common_id_token_claims(
        id_token, client_id=client_id, expected_nonce=expected_nonce, now=now
    )
    expected_iss = f"https://login.microsoftonline.com/{tenant_id}/v2.0"
    if str(claims.get("iss") or "") != expected_iss:
        raise AuthError("ID token issuer mismatch.")
    if str(claims.get("tid") or "") != tenant_id:
        raise AuthError("ID token tenant mismatch.")
    oid = str(claims.get("oid") or "").strip()
    if not oid:
        raise AuthError("ID token missing immutable oid claim.")
    return claims


def decode_and_validate_oidc_id_token(
    id_token: str,
    provider: str,
    cfg: Dict[str, Any],
    expected_nonce: str,
    now: Optional[float] = None,
) -> Tuple[Dict[str, Any], str]:
    """Validate ID token for `provider` and return `(claims, immutable_subject)`."""
    slug = _normalize_provider(provider)
    if slug == "entra":
        claims = decode_and_validate_id_token(
            id_token,
            tenant_id=str(cfg["tenant_id"]),
            client_id=str(cfg["client_id"]),
            expected_nonce=expected_nonce,
            now=now,
        )
        return claims, f"{cfg['tenant_id']}:{str(claims['oid']).strip()}"

    claims = _validate_common_id_token_claims(
        id_token,
        client_id=str(cfg["client_id"]),
        expected_nonce=expected_nonce,
        now=now,
    )
    iss = str(claims.get("iss") or "").strip().rstrip("/")
    if slug == "google":
        if iss not in GOOGLE_VALID_ISSUERS:
            raise AuthError("ID token issuer mismatch.")
        hosted_domains = tuple(cfg.get("hosted_domains") or ())
        if hosted_domains:
            hd = str(claims.get("hd") or "").strip().lower().rstrip(".")
            if not hd or hd not in hosted_domains:
                raise AuthError("Google account is not in an allowed Workspace domain.")
        sub = str(claims.get("sub") or "").strip()
        if not sub:
            raise AuthError("ID token missing immutable sub claim.")
        return claims, sub

    # Generic OIDC
    expected_iss = str(cfg.get("issuer") or "").strip().rstrip("/")
    if not expected_iss or iss != expected_iss:
        raise AuthError("ID token issuer mismatch.")
    sub = str(claims.get("sub") or "").strip()
    if not sub:
        raise AuthError("ID token missing immutable sub claim.")
    return claims, f"{expected_iss}:{sub}"


def _hash_browser_binding(raw_binding: Optional[str]) -> str:
    if not raw_binding:
        return ""
    return hashlib.sha256(str(raw_binding).encode("utf-8")).hexdigest()


def start_oidc_login(
    conn: sqlite3.Connection,
    redirect_uri: str,
    provider: str = "entra",
    *,
    browser_binding: Optional[str] = None,
) -> str:
    """Create PKCE/state/nonce row bound to `provider` (and optional browser cookie) and return authorize URL."""
    slug = _normalize_provider(provider)
    cfg = get_oidc_config(slug)
    if not is_provider_configured(slug):
        raise ValidationError(f"{cfg['label']} OIDC is not configured.")

    state = secrets.token_urlsafe(24)
    nonce = secrets.token_urlsafe(24)
    verifier = secrets.token_urlsafe(48)
    challenge = _pkce_challenge_s256(verifier)
    binding_hash = _hash_browser_binding(browser_binding)
    now = _CLOCK()

    with DB_LOCK:
        with conn:
            conn.execute("DELETE FROM oidc_auth_states WHERE expires_at <= ?", (now,))
            conn.execute(
                """
                INSERT INTO oidc_auth_states
                  (state, provider, nonce, code_verifier, browser_binding_hash, created_at, expires_at)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (state, slug, nonce, verifier, binding_hash, now, now + OIDC_STATE_TTL_SECONDS),
            )

    params: Dict[str, str] = {
        "client_id": str(cfg["client_id"]),
        "response_type": "code",
        "redirect_uri": redirect_uri,
        "scope": str(cfg.get("scopes") or "openid profile email"),
        "state": state,
        "nonce": nonce,
        "code_challenge": challenge,
        "code_challenge_method": "S256",
    }
    if slug == "entra":
        params["response_mode"] = "query"
    elif slug == "google":
        hosted_domains = tuple(cfg.get("hosted_domains") or ())
        if len(hosted_domains) == 1:
            params["hd"] = hosted_domains[0]

    sep = "&" if "?" in str(cfg["authorize_url"]) else "?"
    return f"{cfg['authorize_url']}{sep}{urllib.parse.urlencode(params)}"


class _NoRedirectHandler(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req: Any, fp: Any, code: int, msg: str, headers: Any, newurl: str) -> Any:
        raise AuthError("OIDC token endpoint must not redirect.")


def _default_token_fetcher(token_url: str, form_data: Dict[str, str]) -> Dict[str, Any]:
    if not _is_valid_https_url(token_url):
        raise AuthError("OIDC token endpoint must be a valid HTTPS URL.")
    encoded = urllib.parse.urlencode(form_data).encode("utf-8")
    req = urllib.request.Request(
        token_url,
        data=encoded,
        headers={"Content-Type": "application/x-www-form-urlencoded", "Accept": "application/json"},
        method="POST",
    )
    opener = urllib.request.build_opener(_NoRedirectHandler())
    try:
        with opener.open(req, timeout=15) as resp:
            raw = resp.read().decode("utf-8")
    except AuthError:
        raise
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


def _extract_verified_email_for_linking(
    provider: str, claims: Dict[str, Any], label: str
) -> str:
    if provider == "entra":
        email_claim = str(
            claims.get("email") or claims.get("preferred_username") or ""
        ).strip()
        if not email_claim:
            raise AuthError(f"{label} account did not provide an email claim.")
        return email_claim

    # Google & Generic OIDC MUST assert strict boolean email_verified == True before linking by email.
    if claims.get("email_verified") is not True:
        raise AuthError(f"{label} account must have a verified email address.")
    email_claim = str(claims.get("email") or "").strip()
    if not email_claim:
        raise AuthError(f"{label} account did not provide an email claim.")
    return email_claim


def complete_oidc_callback(
    conn: sqlite3.Connection,
    code: str,
    state: str,
    redirect_uri: str,
    token_fetcher: Optional[Callable[[str, Dict[str, str]], Dict[str, Any]]] = None,
    provider: str = "entra",
    *,
    browser_binding: Optional[str] = None,
) -> Tuple[Dict[str, Any], str]:
    """Exchange OIDC code, validate claims, resolve/link immutable `(provider, subject)`, and issue session."""
    from lc_engine.identity.sessions import create_session
    from lc_engine.org import get_user_by_id

    slug = _normalize_provider(provider)
    cfg = get_oidc_config(slug)
    if not is_provider_configured(slug):
        raise ValidationError(f"{cfg['label']} OIDC is not configured.")
    if not code or not state:
        raise AuthError("Missing OIDC code or state.")

    now = _CLOCK()
    with DB_LOCK:
        row = conn.execute(
            "SELECT provider, nonce, code_verifier, browser_binding_hash, expires_at FROM oidc_auth_states WHERE state = ?",
            (state,),
        ).fetchone()
        if row is not None:
            with conn:
                conn.execute("DELETE FROM oidc_auth_states WHERE state = ?", (state,))
    if row is None or float(row["expires_at"]) <= now:
        raise AuthError("Invalid or expired OIDC state.")
    expected_binding = str(row["browser_binding_hash"] or "")
    if expected_binding:
        actual_binding = _hash_browser_binding(browser_binding)
        if not actual_binding or not hmac.compare_digest(actual_binding, expected_binding):
            record_security_event(
                conn,
                "oidc_state_binding_mismatch",
                meta={"provider": slug},
            )
            raise AuthError("Invalid or expired OIDC session state.")
    if str(row["provider"] or "entra") != slug:
        record_security_event(
            conn,
            "oidc_state_provider_mismatch",
            meta={"expected": slug, "actual": str(row["provider"] or "")},
        )
        raise AuthError("OIDC state does not match this sign-in provider.")

    fetcher = token_fetcher or _default_token_fetcher
    token_payload = fetcher(
        str(cfg["token_url"]),
        {
            "client_id": str(cfg["client_id"]),
            "client_secret": str(cfg["client_secret"]),
            "grant_type": "authorization_code",
            "code": code,
            "redirect_uri": redirect_uri,
            "code_verifier": str(row["code_verifier"]),
        },
    )

    claims, subject = decode_and_validate_oidc_id_token(
        str(token_payload.get("id_token") or ""),
        provider=slug,
        cfg=cfg,
        expected_nonce=str(row["nonce"]),
        now=now,
    )
    now_iso = utc_now_iso()
    label = str(cfg["label"])

    with DB_LOCK:
        ident = conn.execute(
            "SELECT user_id FROM user_identities WHERE provider = ? AND subject = ?",
            (slug, subject),
        ).fetchone()
        if ident is not None:
            uid = int(ident["user_id"])
            u_row = conn.execute(
                "SELECT id, archived_at FROM users WHERE id = ?", (uid,)
            ).fetchone()
            if u_row is None or u_row["archived_at"] is not None:
                record_security_event(
                    conn, "oidc_login_denied_archived", subject_id=uid, meta={"provider": slug}
                )
                raise AuthError("Account is archived or unavailable.")
            with conn:
                conn.execute(
                    "UPDATE user_identities SET last_login_at = ? WHERE provider = ? AND subject = ?",
                    (now_iso, slug, subject),
                )
                record_security_event(
                    conn, "login_success", actor_id=uid, subject_id=uid, meta={"method": slug}
                )
        else:
            # First-time SSO login for this provider: match pre-provisioned active user by verified email,
            # then pin (provider, immutable_subject) forever. Multiple providers may link to the same user.
            try:
                email_claim = _extract_verified_email_for_linking(slug, claims, label)
            except AuthError:
                record_security_event(
                    conn, "oidc_login_denied_no_email", meta={"provider": slug}
                )
                raise
            matches = conn.execute(
                "SELECT id FROM users WHERE email = ? COLLATE NOCASE AND archived_at IS NULL",
                (email_claim,),
            ).fetchall()
            if len(matches) != 1:
                record_security_event(
                    conn, "oidc_login_denied_unprovisioned", meta={"provider": slug}
                )
                raise AuthError(
                    f"No matching active account is provisioned for this {label} email."
                )
            uid = int(matches[0]["id"])
            existing_for_provider = conn.execute(
                "SELECT subject FROM user_identities WHERE provider = ? AND user_id = ?",
                (slug, uid),
            ).fetchone()
            if existing_for_provider is not None:
                record_security_event(
                    conn,
                    "oidc_login_denied_subject_conflict",
                    subject_id=uid,
                    meta={"provider": slug},
                )
                raise AuthError(
                    f"Account is already bound to a different {label} identity."
                )
            with conn:
                conn.execute(
                    """
                    INSERT INTO user_identities (provider, subject, user_id, created_at, last_login_at)
                    VALUES (?, ?, ?, ?, ?)
                    """,
                    (slug, subject, uid, now_iso, now_iso),
                )
                record_security_event(
                    conn,
                    "oidc_identity_linked",
                    actor_id=uid,
                    subject_id=uid,
                    meta={"provider": slug},
                )
                record_security_event(
                    conn, "login_success", actor_id=uid, subject_id=uid, meta={"method": slug}
                )

    session_token = create_session(conn, uid, auth_method=slug)
    return get_user_by_id(conn, uid), session_token
