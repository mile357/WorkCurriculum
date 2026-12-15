"""WorkCurriculum HTTP server (Python 3 stdlib ThreadingHTTPServer).

Routing is a declarative table of `Route(method, pattern, handler, policy)` entries.
Each route's `policy` declares its authentication & capability requirement
(`public`, `session`, `curriculum`, `admin`), enforced centrally before the handler
runs, with subject-scoped checks delegated to `lc_engine/authz.py`.
"""

from __future__ import annotations

import json
import mimetypes
import os
import re
import secrets
import signal
import sqlite3
import sys
import threading
import time
import urllib.error
import urllib.parse
from dataclasses import dataclass, field
from datetime import datetime, timezone
from http.cookies import SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Pattern, Tuple

from lc_engine import authz
from lc_engine.audit_log import list_security_events, record_security_event
from lc_engine.backups import BackupScheduler, create_backup_archive
from lc_engine.db import DB_ERRORS, DB_LOCK, get_connection, init_db, is_connection_encrypted, utc_now_iso
from lc_engine.db_packs import (
    catalog_for,
    clone_skill_to_individual_pack,
    create_assignment,
    create_assignments_batch,
    create_db_pack,
    delete_db_pack,
    get_db_pack,
    list_assignments,
    list_db_packs,
    revoke_assignment,
    update_db_pack,
    upsert_db_pack_entity,
    validate_and_import_bundle,
)
from lc_engine.errors import (
    AppError,
    AuthError,
    ForbiddenError,
    NotFoundError,
    RateLimitError,
    UnsupportedMediaTypeError,
    ValidationError,
)
from lc_engine.graph import get_quiz_schema_version
from lc_engine.identity import (
    SESSION_COOKIE_NAME_DEV,
    SESSION_COOKIE_NAME_HTTPS,
    begin_totp_setup,
    bootstrap_super_admin,
    change_own_password,
    complete_oidc_callback,
    disable_totp,
    enable_totp,
    ensure_setup_token,
    extract_client_ip,
    get_local_auth_mode,
    get_oidc_config,
    get_session_absolute_hours,
    get_session_user,
    is_oidc_enabled,
    list_enabled_oidc_providers,
    login_with_password,
    revoke_all_user_sessions,
    revoke_session,
    start_oidc_login,
    verify_mfa_challenge,
)
from lc_engine.ledger import (
    acknowledge_celebrations,
    build_learner_state,
    build_team_view,
    cancel_signoff_request,
    commit_rollback,
    create_signoff_request,
    get_active_skill_ids,
    get_audit_log,
    get_latest_placement_submission,
    grant_endorsement,
    list_admin_users_with_stats,
    list_pending_placements,
    list_signoff_requests,
    preview_rollback,
    resolve_signoff_request,
    review_placement_submission,
    search_people,
    set_user_tree_visibility,
    submit_placement_quiz,
    toggle_active_skill,
    undo_rollback,
)
from lc_engine.ledger.standings import level_to_x2
from lc_engine.logging_setup import log_access, log_event, log_exception, new_request_id
from lc_engine.org import (
    _UNSET,
    archive_user,
    create_user,
    create_visibility_grant,
    get_ancestor_ids,
    import_users_csv,
    list_visibility_grants,
    purge_archived_user,
    restore_user,
    revoke_visibility_grant,
    set_mentor_listing_opt_in,
    update_user,
    update_user_preferences,
)
from lc_engine.packs import create_custom_skill, get_packs_dir, load_catalog, save_override, set_pack_disabled
from lc_engine.sync import (
    apply_github_sync,
    check_all_github_syncs,
    check_github_sync,
    inspect_github_repo,
    install_packs_from_session,
    list_pack_sources,
    remove_pack,
    save_pack_source,
)

ROOT_DIR = Path(__file__).resolve().parent
PUBLIC_DIR = ROOT_DIR / "public"
THEMES_DIR = PUBLIC_DIR / "themes"

CSP_HEADER = (
    "default-src 'self'; "
    "script-src 'self'; "
    "style-src 'self' 'unsafe-inline'; "
    "img-src 'self' data: blob:; "
    "font-src 'self' data:; "
    "object-src 'none'; "
    "base-uri 'self'; "
    "form-action 'self'; "
    "frame-ancestors 'none'"
)

_CONTROL_CHARS_RE = re.compile(r"[\x00-\x1f\x7f]")


def is_trust_proxy_enabled() -> bool:
    """Return True only when TRUST_PROXY is explicitly enabled (1/true/yes/on)."""
    return os.environ.get("TRUST_PROXY", "").strip().lower() in ("1", "true", "yes", "on")


def _normalize_origin_parts(scheme: str, parsed: urllib.parse.ParseResult) -> str:
    """Normalize an HTTP(S) origin to `scheme://host[:non-default-port]`."""
    sch = scheme.lower()
    host = (parsed.hostname or "").lower()
    if ":" in host and not host.startswith("["):
        host = f"[{host}]"
    port = parsed.port
    default_port = 443 if sch == "https" else 80
    if port is None or port == default_port:
        return f"{sch}://{host}"
    return f"{sch}://{host}:{port}"


def get_public_origin() -> str:
    """Return normalized WC_PUBLIC_ORIGIN (`scheme://host[:port]`) or '' when unset.

    Raises RuntimeError if WC_PUBLIC_ORIGIN is set to a malformed origin (bad scheme,
    missing host, userinfo, path, query, fragment, or control characters).
    """
    raw = os.environ.get("WC_PUBLIC_ORIGIN", "")
    if not raw or not raw.strip():
        return ""
    if _CONTROL_CHARS_RE.search(raw):
        raise RuntimeError("Invalid WC_PUBLIC_ORIGIN: control characters are not allowed.")
    trimmed = raw.strip().rstrip("/")
    if any(ch.isspace() for ch in trimmed):
        raise RuntimeError("Invalid WC_PUBLIC_ORIGIN: whitespace is not allowed.")
    parsed = urllib.parse.urlparse(trimmed)
    scheme = (parsed.scheme or "").lower()
    if scheme not in ("http", "https"):
        raise RuntimeError("Invalid WC_PUBLIC_ORIGIN: scheme must be http or https.")
    if not parsed.netloc or not parsed.hostname:
        raise RuntimeError("Invalid WC_PUBLIC_ORIGIN: host is required.")
    if parsed.username is not None or parsed.password is not None:
        raise RuntimeError("Invalid WC_PUBLIC_ORIGIN: userinfo is not allowed.")
    if parsed.path not in ("", "/") or parsed.params or parsed.query or parsed.fragment:
        raise RuntimeError("Invalid WC_PUBLIC_ORIGIN: path, query, and fragment are not allowed.")
    try:
        return _normalize_origin_parts(scheme, parsed)
    except ValueError as exc:
        raise RuntimeError("Invalid WC_PUBLIC_ORIGIN: invalid port.") from exc


def is_pack_sync_allowed() -> bool:
    """Return False when WC_ALLOW_PACK_SYNC is explicitly disabled (0/false/no/off).

    Defaults to True when unset/empty so local development and existing sync tests
    continue working; hardened container deployments explicitly set WC_ALLOW_PACK_SYNC=0.
    """
    raw = os.environ.get("WC_ALLOW_PACK_SYNC", "").strip().lower()
    if not raw:
        return True
    return raw not in ("0", "false", "no", "off")


def validate_runtime_security_config() -> Dict[str, Any]:
    """Validate runtime HTTP security configuration (fails fast on bad WC_PUBLIC_ORIGIN)."""
    return {
        "public_origin": get_public_origin(),
        "trust_proxy": is_trust_proxy_enabled(),
        "pack_sync_allowed": is_pack_sync_allowed(),
    }


def _sanitize_host_header(raw: Optional[str]) -> str:
    """Extract a clean single host[:port] value, returning '' if malformed."""
    if not raw or _CONTROL_CHARS_RE.search(raw):
        return ""
    val = raw.split(",", 1)[0].strip()
    if not val or any(ch.isspace() for ch in val):
        return ""
    if any(ch in val for ch in ("/", "\\", "@", "?", "#", '"', "'", "<", ">")):
        return ""
    try:
        parsed = urllib.parse.urlparse(f"http://{val}")
        _ = parsed.port
    except ValueError:
        return ""
    if (
        not parsed.hostname
        or parsed.username is not None
        or parsed.password is not None
        or parsed.path
        or parsed.params
        or parsed.query
        or parsed.fragment
    ):
        return ""
    return val

MAX_JSON_BODY_BYTES = 2 * 1024 * 1024
DEFAULT_MAX_CONCURRENT_REQUESTS = 64
REQUEST_SLOT_WAIT_SECONDS = 5.0
BACKUP_DB_ARCNAME = "workcurriculum.db"

MIME_OVERRIDES = {
    ".html": "text/html; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".js": "application/javascript; charset=utf-8",
    ".mjs": "application/javascript; charset=utf-8",
    ".json": "application/json; charset=utf-8",
    ".webmanifest": "application/manifest+json; charset=utf-8",
    ".svg": "image/svg+xml",
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".ico": "image/x-icon",
    ".woff2": "font/woff2",
    ".woff": "font/woff",
    ".ttf": "font/ttf",
}


def discover_themes(themes_dir: Path = THEMES_DIR) -> List[Dict[str, Any]]:
    """Auto-discover public/themes/*/theme.json."""
    if not themes_dir.is_dir():
        return []
    themes: List[Dict[str, Any]] = []
    for entry in sorted(themes_dir.iterdir(), key=lambda p: p.name.lower()):
        if not entry.is_dir():
            continue
        manifest = entry / "theme.json"
        if not manifest.is_file():
            continue
        try:
            with manifest.open("r", encoding="utf-8") as fh:
                data = json.load(fh)
        except (OSError, json.JSONDecodeError):
            continue
        if not isinstance(data, dict):
            continue
        theme_id = str(data.get("id") or entry.name).strip()
        stylesheet = str(data.get("stylesheet") or "theme.css").strip().lstrip("/")
        item = dict(data)
        item["id"] = theme_id
        item.setdefault("name", theme_id.title())
        item["stylesheetUrl"] = f"/themes/{entry.name}/{stylesheet}"
        themes.append(item)

    themes.sort(key=lambda t: (int(t.get("order", 999)), str(t.get("name", "")).lower()))
    return themes


def _count_incoming_requests(conn: sqlite3.Connection, user_id: int) -> int:
    now = utc_now_iso()
    with DB_LOCK:
        row = conn.execute(
            """
            SELECT COUNT(*)
            FROM signoff_requests sr
            JOIN users lu ON lu.id = sr.learner_id
            WHERE sr.approver_id = ? AND sr.status = 'pending' AND sr.expires_at > ?
              AND lu.archived_at IS NULL
            """,
            (int(user_id), now),
        ).fetchone()
    return int(row[0]) if row is not None else 0


def compute_default_view(
    user: Dict[str, Any], active_skill_count: int, incoming_request_count: int = 0
) -> str:
    if (
        user.get("has_reports")
        or user.get("is_super_admin")
        or user.get("can_author_curricula")
        or incoming_request_count > 0
    ):
        return "team"
    return "home" if active_skill_count > 0 else "tree"


def _parse_int_param(value: Any, name: str) -> int:
    if isinstance(value, bool):
        raise ValidationError(f"Invalid integer for {name}.")
    try:
        return int(value)
    except (TypeError, ValueError) as exc:
        raise ValidationError(f"Invalid integer for {name}.") from exc


def _parse_optional_int(value: Optional[str], name: str) -> Optional[int]:
    if value is None or str(value).strip() == "":
        return None
    return _parse_int_param(value, name)


def _parse_if_match_revision(raw: Optional[str]) -> Optional[int]:
    """Parse an integer revision from an HTTP `If-Match` header (e.g. `\"3\"`, `W/\"3\"`, or `3`)."""
    if raw is None or not str(raw).strip():
        return None
    val = str(raw).strip()
    if val.startswith("W/"):
        val = val[2:].strip()
    if len(val) >= 2 and val[0] == '"' and val[-1] == '"':
        val = val[1:-1].strip()
    return _parse_int_param(val, "If-Match")


def _max_concurrent_requests() -> int:
    raw = os.environ.get("WC_MAX_CONCURRENT_REQUESTS", "").strip()
    if not raw:
        return DEFAULT_MAX_CONCURRENT_REQUESTS
    try:
        return max(1, int(raw))
    except ValueError:
        return DEFAULT_MAX_CONCURRENT_REQUESTS


# ---------------------------------------------------------------------------
# Declarative route table
# ---------------------------------------------------------------------------

AUTH_PUBLIC = "public"
AUTH_SESSION = "session"
AUTH_CURRICULUM = "curriculum"
AUTH_ADMIN = "admin"

_PARAM_RE = re.compile(r"\{([a-z_][a-z0-9_]*)(?::(int|str))?\}")


@dataclass(frozen=True)
class Route:
    """One API endpoint: `(method, pattern, handler, policy)`."""

    method: str
    pattern: str
    handler: str
    policy: Dict[str, Any] = field(default_factory=dict)
    regex: Pattern[str] = field(init=False, compare=False, repr=False)
    converters: Tuple[Tuple[str, str], ...] = field(init=False, compare=False, repr=False)
    template: str = field(init=False, compare=False)

    def __post_init__(self) -> None:
        converters: List[Tuple[str, str]] = []
        regex_parts: List[str] = []
        pos = 0
        for m in _PARAM_RE.finditer(self.pattern):
            regex_parts.append(re.escape(self.pattern[pos : m.start()]))
            regex_parts.append(f"(?P<{m.group(1)}>[^/]+)")
            converters.append((m.group(1), m.group(2) or "str"))
            pos = m.end()
        regex_parts.append(re.escape(self.pattern[pos:]))
        object.__setattr__(self, "regex", re.compile("^" + "".join(regex_parts) + "$"))
        object.__setattr__(self, "converters", tuple(converters))
        object.__setattr__(self, "template", _PARAM_RE.sub(lambda m: "{" + m.group(1) + "}", self.pattern))

    @property
    def auth(self) -> str:
        return str(self.policy.get("auth", AUTH_ADMIN))

    @property
    def require_pack_sync(self) -> bool:
        return bool(self.policy.get("require_pack_sync", False))

    def match(self, path: str) -> Optional[Dict[str, Any]]:
        m = self.regex.match(path)
        if m is None:
            return None
        params: Dict[str, Any] = {}
        for name, conv in self.converters:
            raw = urllib.parse.unquote(m.group(name))
            params[name] = _parse_int_param(raw, name) if conv == "int" else raw
        return params


def _r(method: str, pattern: str, handler: str, auth: str, **policy: Any) -> Route:
    meta = {"auth": auth}
    meta.update(policy)
    return Route(method, pattern, handler, meta)


ROUTES: Tuple[Route, ...] = (
    # --- Health, Themes & Auth ---
    _r("GET", "/api/health", "h_health", AUTH_PUBLIC),
    _r("GET", "/api/themes", "h_themes", AUTH_PUBLIC),
    _r("GET", "/api/auth/bootstrap-status", "h_bootstrap_status", AUTH_PUBLIC),
    _r("POST", "/api/auth/bootstrap", "h_bootstrap", AUTH_PUBLIC),
    _r("POST", "/api/auth/login", "h_login", AUTH_PUBLIC),
    _r("POST", "/api/auth/mfa/verify", "h_mfa_verify", AUTH_PUBLIC),
    _r("GET", "/api/auth/oidc/login", "h_oidc_login", AUTH_PUBLIC),
    _r("GET", "/api/auth/oidc/callback", "h_oidc_callback", AUTH_PUBLIC),
    _r("GET", "/api/auth/oidc/{provider}/login", "h_oidc_login", AUTH_PUBLIC),
    _r("GET", "/api/auth/oidc/{provider}/callback", "h_oidc_callback", AUTH_PUBLIC),
    _r("POST", "/api/auth/logout", "h_logout", AUTH_PUBLIC),
    _r("POST", "/api/auth/logout-all", "h_logout_all", AUTH_SESSION),
    _r("GET", "/api/auth/me", "h_me", AUTH_SESSION),
    # --- Account Preferences & Security ---
    _r("PUT", "/api/me/preferences", "h_me_preferences", AUTH_SESSION),
    _r("PUT", "/api/me/mentor-opt-in", "h_me_mentor_opt_in", AUTH_SESSION),
    _r("PUT", "/api/me/password", "h_me_password", AUTH_SESSION),
    _r("GET", "/api/me/mfa/totp", "h_me_totp_get", AUTH_SESSION),
    _r("POST", "/api/me/mfa/totp", "h_me_totp_enable", AUTH_SESSION),
    _r("DELETE", "/api/me/mfa/totp", "h_me_totp_disable", AUTH_SESSION),
    # --- Learner State, Team, Search, Sign-Off Requests & Endorsements ---
    _r("GET", "/api/state", "h_state", AUTH_SESSION, subject_from="query:learner_id"),
    _r("GET", "/api/team", "h_team", AUTH_SESSION, subject_from="query:root"),
    _r("GET", "/api/people/search", "h_people_search", AUTH_SESSION),
    _r("POST", "/api/me/celebrations/ack", "h_celebrations_ack", AUTH_SESSION),
    _r("POST", "/api/active-skills/toggle", "h_active_toggle", AUTH_SESSION),
    _r("PUT", "/api/me/trees", "h_me_trees", AUTH_SESSION, subject_from="body:learner_id"),
    _r("POST", "/api/endorsements", "h_endorse", AUTH_SESSION, subject_from="body:learner_id"),
    _r("POST", "/api/signoff-requests", "h_signoff_create", AUTH_SESSION),
    _r("GET", "/api/signoff-requests", "h_signoff_list", AUTH_SESSION),
    _r("POST", "/api/signoff-requests/{request_id:int}/resolve", "h_signoff_resolve", AUTH_SESSION),
    _r("DELETE", "/api/signoff-requests/{request_id:int}", "h_signoff_cancel", AUTH_SESSION),
    # --- Knowledge Checks (Placement Quizzes, strict 2.0 cap) ---
    _r("GET", "/api/domains/{domain_id}/quiz", "h_quiz_get", AUTH_SESSION, subject_from="query:learner_id"),
    _r("POST", "/api/domains/{domain_id}/quiz/submit", "h_quiz_submit", AUTH_SESSION, subject_from="body:learner_id"),
    _r("GET", "/api/admin/placements", "h_placements_list", AUTH_SESSION),
    _r("POST", "/api/admin/placements/{submission_id:int}/review", "h_placement_review", AUTH_SESSION),
    # --- Super Admin: Backup, Users, Grants, Security Events, Audit & Rollbacks ---
    _r("GET", "/api/admin/backup", "h_backup", AUTH_ADMIN),
    _r("GET", "/api/admin/users", "h_users_list", AUTH_ADMIN),
    _r("POST", "/api/admin/users", "h_users_create", AUTH_ADMIN),
    _r("POST", "/api/admin/users/import-csv", "h_users_import_csv", AUTH_ADMIN),
    _r("PUT", "/api/admin/users/{user_id:int}", "h_users_update", AUTH_ADMIN),
    _r("DELETE", "/api/admin/users/{user_id:int}", "h_users_archive", AUTH_ADMIN),
    _r("POST", "/api/admin/users/{user_id:int}/restore", "h_users_restore", AUTH_ADMIN),
    _r("POST", "/api/admin/users/{user_id:int}/purge", "h_users_purge", AUTH_ADMIN),
    _r("GET", "/api/admin/visibility-grants", "h_grants_list", AUTH_ADMIN),
    _r("POST", "/api/admin/visibility-grants", "h_grants_create", AUTH_ADMIN),
    _r("DELETE", "/api/admin/visibility-grants/{grant_id:int}", "h_grants_revoke", AUTH_ADMIN),
    _r("GET", "/api/admin/security-events", "h_security_events", AUTH_ADMIN),
    _r("GET", "/api/admin/audit", "h_audit", AUTH_ADMIN),
    _r("POST", "/api/admin/rollbacks/preview", "h_rollback_preview", AUTH_ADMIN),
    _r("POST", "/api/admin/rollbacks", "h_rollback_commit", AUTH_ADMIN),
    _r("POST", "/api/admin/rollbacks/{batch_id:int}/undo", "h_rollback_undo", AUTH_ADMIN),
    # --- Curriculum Authors (is_super_admin OR can_author_curricula) ---
    _r("GET", "/api/admin/curriculum", "h_curriculum", AUTH_CURRICULUM),
    _r("PUT", "/api/admin/curriculum/override", "h_curriculum_override", AUTH_CURRICULUM),
    _r("POST", "/api/admin/curriculum/custom-skill", "h_custom_skill", AUTH_CURRICULUM),
    _r("GET", "/api/admin/sync/sources", "h_sync_sources_list", AUTH_CURRICULUM),
    _r("POST", "/api/admin/sync/sources", "h_sync_sources_save", AUTH_CURRICULUM, require_pack_sync=True),
    _r("POST", "/api/admin/sync/check-all", "h_sync_check_all", AUTH_CURRICULUM, require_pack_sync=True),
    _r("POST", "/api/admin/sync/check", "h_sync_check", AUTH_CURRICULUM, require_pack_sync=True),
    _r("POST", "/api/admin/sync/apply", "h_sync_apply", AUTH_CURRICULUM, require_pack_sync=True),
    _r("POST", "/api/admin/packs/toggle", "h_packs_toggle", AUTH_CURRICULUM),
    _r("POST", "/api/admin/packs/remove", "h_packs_remove", AUTH_CURRICULUM),
    _r("POST", "/api/admin/sync/inspect-repo", "h_sync_inspect_repo", AUTH_CURRICULUM, require_pack_sync=True),
    _r("POST", "/api/admin/sync/install-packs", "h_sync_install_packs", AUTH_CURRICULUM, require_pack_sync=True),
    # --- M4: DB-Stored Packs, Immutable Individual Clones, Assignments & Import ---
    _r("GET", "/api/curricula/db-packs", "h_db_packs_list", AUTH_SESSION),
    _r("POST", "/api/curricula/db-packs", "h_db_packs_create", AUTH_SESSION),
    _r("POST", "/api/curricula/db-packs/clone-skill", "h_db_packs_clone_skill", AUTH_SESSION),
    _r("GET", "/api/curricula/db-packs/{pack_id}", "h_db_packs_get", AUTH_SESSION),
    _r("PUT", "/api/curricula/db-packs/{pack_id}", "h_db_packs_update", AUTH_SESSION),
    _r("DELETE", "/api/curricula/db-packs/{pack_id}", "h_db_packs_delete", AUTH_SESSION),
    _r("PUT", "/api/curricula/db-packs/{pack_id}/entities", "h_db_packs_entity_upsert", AUTH_SESSION),
    _r("GET", "/api/curricula/assignments", "h_assignments_list", AUTH_SESSION),
    _r("POST", "/api/curricula/assignments", "h_assignments_create", AUTH_SESSION),
    _r("DELETE", "/api/curricula/assignments/{assignment_id:int}", "h_assignments_revoke", AUTH_SESSION),
    _r("POST", "/api/curricula/import", "h_curricula_import", AUTH_SESSION),
)


def resolve_route(method: str, path: str) -> Tuple[Optional[Route], Dict[str, Any]]:
    """Return the first route matching (method, path) and its converted path params."""
    for route in ROUTES:
        if route.method != method:
            continue
        params = route.match(path)
        if params is not None:
            return route, params
    return None, {}


@dataclass
class RequestContext:
    """Per-request inputs handed to route handlers."""

    conn: sqlite3.Connection
    packs_dir: Optional[Path]
    query: Dict[str, List[str]]
    params: Dict[str, Any]
    user: Optional[Dict[str, Any]]

    def q(self, name: str) -> Optional[str]:
        values = self.query.get(name)
        return values[0] if values else None


# ---------------------------------------------------------------------------
# Server with bounded request concurrency
# ---------------------------------------------------------------------------


class WorkCurriculumServer(ThreadingHTTPServer):
    """Threaded HTTP server carrying the shared SQLite connection and a bounded worker pool."""

    allow_reuse_address = True
    daemon_threads = True

    def __init__(
        self,
        server_address: Tuple[str, int],
        RequestHandlerClass: Any,
        conn: Optional[sqlite3.Connection] = None,
        public_dir: Path = PUBLIC_DIR,
        packs_dir: Optional[Path] = None,
        max_concurrent_requests: Optional[int] = None,
    ) -> None:
        self.conn = conn if conn is not None else init_db(get_connection())
        self.public_dir = Path(public_dir)
        self.packs_dir = Path(packs_dir) if packs_dir is not None else None
        self.max_concurrent_requests = (
            max(1, int(max_concurrent_requests))
            if max_concurrent_requests is not None
            else _max_concurrent_requests()
        )
        self.request_slot_wait_seconds = REQUEST_SLOT_WAIT_SECONDS
        self._request_slots = threading.BoundedSemaphore(self.max_concurrent_requests)
        super().__init__(server_address, RequestHandlerClass)

    def process_request(self, request: Any, client_address: Any) -> None:
        if not self._request_slots.acquire(timeout=self.request_slot_wait_seconds):
            self._reject_overloaded(request)
            return
        try:
            super().process_request(request, client_address)
        except BaseException:
            self._request_slots.release()
            raise

    def process_request_thread(self, request: Any, client_address: Any) -> None:
        try:
            super().process_request_thread(request, client_address)
        finally:
            self._request_slots.release()

    def _reject_overloaded(self, request: Any) -> None:
        log_event("request_rejected_overloaded", level="warning", limit=self.max_concurrent_requests)
        try:
            request.settimeout(2.0)
            request.sendall(
                b"HTTP/1.1 503 Service Unavailable\r\n"
                b"Content-Type: application/json; charset=utf-8\r\n"
                b"Cache-Control: no-store\r\n"
                b"X-Content-Type-Options: nosniff\r\n"
                b"X-Frame-Options: DENY\r\n"
                b"Referrer-Policy: same-origin\r\n"
                b"Cross-Origin-Opener-Policy: same-origin\r\n"
                b"Retry-After: 1\r\n"
                b"Connection: close\r\n"
                b"Content-Length: 30\r\n\r\n"
                b'{"error": "Server is busy."}\r\n'
            )
        except OSError:
            pass
        finally:
            self.shutdown_request(request)

    def handle_error(self, request: Any, client_address: Any) -> None:
        _, exc, _ = sys.exc_info()
        if isinstance(exc, BaseException):
            log_exception(exc, route="server")
        else:
            log_event("server_request_error", level="error")


OIDC_STATE_COOKIE_NAME_HTTPS = "__Host-wc_oidc_state"
OIDC_STATE_COOKIE_NAME_DEV = "wc_oidc_state"
_MUST_CHANGE_ALLOWED_HANDLERS = frozenset({"h_me", "h_me_password", "h_logout", "h_logout_all"})

# ---------------------------------------------------------------------------
# Request handler
# ---------------------------------------------------------------------------


class WorkCurriculumHandler(BaseHTTPRequestHandler):
    """REST API (declarative route table) + CSP-safe static file handler."""

    server: WorkCurriculumServer
    timeout = 30

    # --- per-request bookkeeping -------------------------------------------------

    def _begin_request(self) -> None:
        self._req_started = time.monotonic()
        self._req_id = new_request_id()
        self._req_route = "unmatched"
        self._req_status = 0
        self._req_user: Optional[Dict[str, Any]] = None
        self._req_user_loaded = False

    def _finish_request(self) -> None:
        user_id = self._req_user["id"] if isinstance(self._req_user, dict) else None
        log_access(
            self.command,
            self._req_route,
            self._req_status,
            (time.monotonic() - self._req_started) * 1000.0,
            user_id=user_id,
            req_id=self._req_id,
        )

    def version_string(self) -> str:
        return "WorkCurriculum"

    def send_response(self, code: int, message: Optional[str] = None) -> None:
        self._req_status = int(code)
        super().send_response(code, message)
        req_id = getattr(self, "_req_id", None)
        if req_id:
            self.send_header("X-Request-Id", req_id)

    def send_error(
        self, code: int, message: Optional[str] = None, explain: Optional[str] = None
    ) -> None:
        """Emit JSON error responses with full security headers (never default BaseHTTP HTML)."""
        try:
            shortmsg = message or self.responses.get(code, ("Error", ""))[0]
        except Exception:
            shortmsg = "Error"
        self.log_error("code %d, message %s", code, shortmsg)
        body = json.dumps({"error": str(shortmsg)}, ensure_ascii=False).encode("utf-8")
        self.send_response(code, shortmsg)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self._send_security_headers()
        self.send_header("Connection", "close")
        self.end_headers()
        if getattr(self, "command", None) != "HEAD" and code >= 200 and code not in (204, 205, 304):
            try:
                self.wfile.write(body)
            except (BrokenPipeError, ConnectionResetError, OSError):
                pass

    def log_request(self, code: Any = "-", size: Any = "-") -> None:
        return

    def log_error(self, format: str, *args: Any) -> None:  # noqa: A002
        code = args[0] if args and isinstance(args[0], int) else None
        log_event("http_protocol_error", level="warning", status=code)

    def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
        log_event("http_server_message", level="info")

    # --- shared helpers -----------------------------------------------------------

    def _conn(self) -> sqlite3.Connection:
        return self.server.conn

    def _public_dir(self) -> Path:
        return self.server.public_dir

    def _packs_dir(self) -> Optional[Path]:
        return self.server.packs_dir

    def _header_all(self, name: str) -> List[str]:
        headers = getattr(self, "headers", None)
        if headers is None:
            return []
        get_all = getattr(headers, "get_all", None)
        if callable(get_all):
            vals = get_all(name) or []
            return [str(v) for v in vals if v]
        target = name.lower()
        return [str(v) for k, v in headers.items() if str(k).lower() == target and v]

    def _client_ip(self) -> str:
        xff_list = self._header_all("X-Forwarded-For")
        hdrs: Dict[str, str] = {}
        if xff_list:
            hdrs["X-Forwarded-For"] = ", ".join(xff_list)
        remote = self.client_address[0] if self.client_address else None
        return extract_client_ip(hdrs, remote)

    def _read_named_cookie(self, names: Tuple[str, ...]) -> Optional[str]:
        raw = self.headers.get("Cookie")
        if not raw:
            return None
        cookie = SimpleCookie()
        try:
            cookie.load(raw)
        except Exception:
            return None
        for name in names:
            morsel = cookie.get(name)
            if morsel is not None and morsel.value:
                return morsel.value
        return None

    def _read_cookie_token(self) -> Optional[str]:
        return self._read_named_cookie((SESSION_COOKIE_NAME_HTTPS, SESSION_COOKIE_NAME_DEV))

    def _read_oidc_state_cookie(self) -> Optional[str]:
        return self._read_named_cookie((OIDC_STATE_COOKIE_NAME_HTTPS, OIDC_STATE_COOKIE_NAME_DEV))

    def _current_user(self) -> Optional[Dict[str, Any]]:
        if not getattr(self, "_req_user_loaded", False):
            self._req_user = get_session_user(self._conn(), self._read_cookie_token())
            self._req_user_loaded = True
        return self._req_user

    def _require_auth(self) -> Dict[str, Any]:
        user = self._current_user()
        if user is None:
            raise AuthError("Authentication required.")
        return user

    def _require_curriculum_author(self) -> Dict[str, Any]:
        user = self._require_auth()
        if not authz.can_manage_curriculum(user):
            raise ForbiddenError("Curriculum authoring permission required.")
        return user

    def _require_admin(self) -> Dict[str, Any]:
        user = self._require_auth()
        if not authz.can_admin_org(user):
            raise ForbiddenError("Org Admin permission required.")
        return user

    def _enforce_policy(self, route: Route) -> Optional[Dict[str, Any]]:
        """Central auth & runtime policy gate (deny-by-default: unknown => admin)."""
        auth_mode = route.auth
        if auth_mode == AUTH_PUBLIC:
            user: Optional[Dict[str, Any]] = None
        elif auth_mode == AUTH_SESSION:
            user = self._require_auth()
        elif auth_mode == AUTH_CURRICULUM:
            user = self._require_curriculum_author()
        else:
            user = self._require_admin()
        if route.require_pack_sync and not is_pack_sync_allowed():
            raise ForbiddenError("External GitHub pack sync is disabled (WC_ALLOW_PACK_SYNC=0).")
        if (
            user is not None
            and user.get("must_change_password")
            and route.handler not in _MUST_CHANGE_ALLOWED_HANDLERS
        ):
            raise ForbiddenError("Password change required before continuing.")
        return user

    def _verify_same_origin(self) -> None:
        """Reject cross-origin browser mutations via Origin / Sec-Fetch-Site checks."""
        raw_origin = self.headers.get("Origin") or ""
        if _CONTROL_CHARS_RE.search(raw_origin):
            raise ForbiddenError("Invalid request Origin.")
        origin = raw_origin.strip()
        public_origin = get_public_origin()
        if origin:
            if origin.lower() == "null":
                raise ForbiddenError("Invalid request Origin.")
            parsed = urllib.parse.urlparse(origin)
            if (
                parsed.scheme not in ("http", "https")
                or not parsed.netloc
                or parsed.username is not None
                or parsed.password is not None
                or parsed.path not in ("", "/")
                or parsed.params
                or parsed.query
                or parsed.fragment
            ):
                raise ForbiddenError("Invalid request Origin.")
            try:
                normalized_origin = _normalize_origin_parts(parsed.scheme, parsed)
            except ValueError as exc:
                raise ForbiddenError("Invalid request Origin.") from exc
            if public_origin:
                if normalized_origin != public_origin:
                    raise ForbiddenError("Cross-origin requests are not allowed.")
                return
            raw_host = ""
            if is_trust_proxy_enabled():
                xfh_list = self._header_all("X-Forwarded-Host")
                if xfh_list:
                    raw_host = ", ".join(xfh_list).split(",", 1)[0].strip()
            if not raw_host:
                raw_host = self.headers.get("Host") or ""
            expected_host = _sanitize_host_header(raw_host)
            if not expected_host:
                raise ForbiddenError("Cross-origin requests are not allowed.")
            expected_scheme = "https" if self._is_https_request() else "http"
            try:
                expected_origin = _normalize_origin_parts(
                    expected_scheme, urllib.parse.urlparse(f"{expected_scheme}://{expected_host}")
                )
            except ValueError as exc:
                raise ForbiddenError("Cross-origin requests are not allowed.") from exc
            if normalized_origin != expected_origin:
                raise ForbiddenError("Cross-origin requests are not allowed.")
            return
        raw_sec_fetch = self.headers.get("Sec-Fetch-Site") or ""
        if _CONTROL_CHARS_RE.search(raw_sec_fetch):
            raise ForbiddenError("Cross-site requests are not allowed.")
        sec_fetch = raw_sec_fetch.strip().lower()
        if sec_fetch and sec_fetch not in ("same-origin", "none"):
            raise ForbiddenError("Cross-site requests are not allowed.")

    def _read_json_body(self) -> Dict[str, Any]:
        raw_len = self.headers.get("Content-Length")
        if raw_len is None or raw_len.strip() == "" or raw_len.strip() == "0":
            return {}
        try:
            length = int(raw_len)
        except ValueError as exc:
            raise ValidationError("Invalid Content-Length.") from exc
        if length < 0 or length > MAX_JSON_BODY_BYTES:
            raise ValidationError("Request payload too large.")
        if length > 0:
            ctype = (self.headers.get("Content-Type") or "").split(";", 1)[0].strip().lower()
            if ctype != "application/json":
                raise UnsupportedMediaTypeError("Content-Type must be application/json.")
        raw = self.rfile.read(length)
        if not raw.strip():
            return {}
        try:
            data = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise ValidationError("Invalid JSON request body.") from exc
        if not isinstance(data, dict):
            raise ValidationError("JSON body must be an object.")
        return data

    def _send_security_headers(self) -> None:
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("Referrer-Policy", "same-origin")
        self.send_header("Cross-Origin-Opener-Policy", "same-origin")
        self.send_header(
            "Permissions-Policy",
            "camera=(), microphone=(), geolocation=(), payment=(), usb=()",
        )
        if self._is_https_request():
            self.send_header("Strict-Transport-Security", "max-age=31536000; includeSubDomains")

    def _send_json(
        self,
        status: int,
        payload: Any,
        extra_headers: Optional[List[Tuple[str, str]]] = None,
    ) -> None:
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self._send_security_headers()
        if extra_headers:
            for k, v in extra_headers:
                self.send_header(k, v)
        self.end_headers()
        if self.command != "HEAD":
            try:
                self.wfile.write(body)
            except (BrokenPipeError, ConnectionResetError):
                pass

    def _send_binary(
        self,
        status: int,
        data: bytes,
        content_type: str,
        extra_headers: Optional[List[Tuple[str, str]]] = None,
    ) -> None:
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self._send_security_headers()
        if extra_headers:
            for k, v in extra_headers:
                self.send_header(k, v)
        self.end_headers()
        if self.command != "HEAD":
            try:
                self.wfile.write(data)
            except (BrokenPipeError, ConnectionResetError):
                pass

    def _send_redirect(
        self, location: str, extra_headers: Optional[List[Tuple[str, str]]] = None
    ) -> None:
        self.send_response(302)
        self.send_header("Location", location)
        self.send_header("Cache-Control", "no-store")
        self._send_security_headers()
        if extra_headers:
            for k, v in extra_headers:
                self.send_header(k, v)
        self.end_headers()

    def _build_admin_backup_zip(self) -> Tuple[bytes, str, Dict[str, Any]]:
        """Create a consistent (separate-key encrypted when DB is encrypted) backup zip archive."""
        zip_bytes, filename, manifest = create_backup_archive(
            self._conn(),
            packs_dir=self._packs_dir(),
        )
        assert zip_bytes is not None
        return zip_bytes, filename, manifest

    def _is_https_request(self) -> bool:
        for env_name in ("WC_SECURE_COOKIES", "LC_SECURE_COOKIES"):
            if os.environ.get(env_name, "").strip().lower() in ("1", "true", "yes", "on"):
                return True
        public_origin = get_public_origin()
        if public_origin.startswith("https://"):
            return True
        headers = getattr(self, "headers", None)
        if is_trust_proxy_enabled() and headers is not None:
            proto_vals = self._header_all("X-Forwarded-Proto")
            if proto_vals:
                forwarded_proto = ", ".join(proto_vals).split(",", 1)[0].strip().lower()
                if forwarded_proto == "https":
                    return True
        return False

    def _use_secure_cookie(self) -> bool:
        return self._is_https_request()

    def _oidc_state_cookie_header(self, binding: str) -> Tuple[str, str]:
        secure = self._use_secure_cookie()
        name = OIDC_STATE_COOKIE_NAME_HTTPS if secure else OIDC_STATE_COOKIE_NAME_DEV
        secure_attr = "; Secure" if secure else ""
        return (
            "Set-Cookie",
            f"{name}={binding}; HttpOnly; SameSite=Lax; Path=/; Max-Age=600{secure_attr}",
        )

    def _clear_oidc_state_cookie_headers(self) -> List[Tuple[str, str]]:
        secure = self._use_secure_cookie()
        headers = [
            ("Set-Cookie", f"{OIDC_STATE_COOKIE_NAME_DEV}=; HttpOnly; SameSite=Lax; Path=/; Max-Age=0")
        ]
        if secure:
            headers.append(
                (
                    "Set-Cookie",
                    f"{OIDC_STATE_COOKIE_NAME_HTTPS}=; HttpOnly; SameSite=Lax; Path=/; Max-Age=0; Secure",
                )
            )
        return headers

    def _session_cookie_header(self, token: str) -> Tuple[str, str]:
        secure = self._use_secure_cookie()
        name = SESSION_COOKIE_NAME_HTTPS if secure else SESSION_COOKIE_NAME_DEV
        max_age = get_session_absolute_hours() * 3600
        secure_attr = "; Secure" if secure else ""
        return (
            "Set-Cookie",
            f"{name}={token}; HttpOnly; SameSite=Lax; Path=/; Max-Age={max_age}{secure_attr}",
        )

    def _clear_cookie_headers(self) -> List[Tuple[str, str]]:
        secure = self._use_secure_cookie()
        headers = [
            ("Set-Cookie", f"{SESSION_COOKIE_NAME_DEV}=; HttpOnly; SameSite=Lax; Path=/; Max-Age=0")
        ]
        if secure:
            headers.append(
                (
                    "Set-Cookie",
                    f"{SESSION_COOKIE_NAME_HTTPS}=; HttpOnly; SameSite=Lax; Path=/; Max-Age=0; Secure",
                )
            )
        return headers

    def _oidc_redirect_uri(self, provider: Optional[str] = None) -> str:
        callback_path = (
            f"/api/auth/oidc/{urllib.parse.quote(provider, safe='')}/callback"
            if provider
            else "/api/auth/oidc/callback"
        )
        public_origin = get_public_origin()
        if public_origin:
            return f"{public_origin}{callback_path}"
        scheme = "https" if self._is_https_request() else "http"
        host = ""
        if is_trust_proxy_enabled():
            xfh_list = self._header_all("X-Forwarded-Host")
            if xfh_list:
                host = _sanitize_host_header(", ".join(xfh_list).split(",", 1)[0].strip())
        if not host:
            host = _sanitize_host_header(self.headers.get("Host"))
        if not host:
            host = "127.0.0.1:8080"
        return f"{scheme}://{host}{callback_path}"

    def _handle_exception(self, exc: Exception) -> None:
        if isinstance(exc, RateLimitError):
            self._send_json(
                exc.status_code,
                {"error": str(exc), "retry_after": exc.retry_after},
                extra_headers=[("Retry-After", str(exc.retry_after))],
            )
        elif isinstance(exc, AppError):
            body_out: Dict[str, Any] = {"error": str(exc)}
            extra_payload = getattr(exc, "payload", None)
            if isinstance(extra_payload, dict):
                body_out.update(extra_payload)
            if hasattr(exc, "current_revision") and "current_revision" not in body_out:
                body_out["current_revision"] = getattr(exc, "current_revision")
            self._send_json(exc.status_code, body_out)
        elif isinstance(exc, ValueError):
            self._send_json(400, {"error": str(exc)})
        elif isinstance(exc, LookupError):
            self._send_json(404, {"error": str(exc)})
        elif isinstance(exc, urllib.error.URLError):
            self._send_json(502, {"error": f"Upstream network error: {exc.reason}"})
        else:
            log_exception(exc, method=self.command, route=self._req_route, req_id=self._req_id)
            self._send_json(500, {"error": "Internal server error.", "request_id": self._req_id})

    # --- HTTP verbs ---------------------------------------------------------------

    def do_HEAD(self) -> None:
        self._handle_verb("GET")

    def do_GET(self) -> None:
        self._handle_verb("GET")

    def do_POST(self) -> None:
        self._handle_verb("POST")

    def do_PUT(self) -> None:
        self._handle_verb("PUT")

    def do_DELETE(self) -> None:
        self._handle_verb("DELETE")

    def _handle_verb(self, method: str) -> None:
        self._begin_request()
        try:
            parsed = urllib.parse.urlparse(self.path)
            path = parsed.path
            if not path.startswith("/api/"):
                try:
                    if method == "GET":
                        self._req_route = "static"
                        self._serve_static(path)
                    else:
                        self._send_json(404, {"error": "Endpoint not found."})
                except Exception as exc:
                    self._handle_exception(exc)
                return
            try:
                if method != "GET":
                    self._verify_same_origin()
                self._dispatch_api(method, path, parsed.query)
            except Exception as exc:
                self._handle_exception(exc)
        finally:
            self._finish_request()

    def _dispatch_api(self, method: str, path: str, query_str: str) -> None:
        norm_path = path.rstrip("/") or "/"
        route, params = resolve_route(method, norm_path)
        if route is None:
            self._send_json(404, {"error": f"Unknown API route: {method} {norm_path}"})
            return
        self._req_route = route.template
        user = self._enforce_policy(route)
        ctx = RequestContext(
            conn=self._conn(),
            packs_dir=self._packs_dir(),
            query=urllib.parse.parse_qs(query_str, keep_blank_values=False),
            params=params,
            user=user,
        )
        handler: Callable[[RequestContext], None] = getattr(self, route.handler)
        handler(ctx)

    def _serve_static(self, url_path: str) -> None:
        pub_root = self._public_dir().resolve()
        decoded_path = urllib.parse.unquote(url_path)
        if "\x00" in decoded_path:
            self._send_json(403, {"error": "Forbidden path."})
            return
        rel = decoded_path.lstrip("/")
        if not rel or decoded_path.endswith("/"):
            rel = "index.html" if not rel else f"{rel}index.html"
        target = (pub_root / rel).resolve()
        try:
            target.relative_to(pub_root)
        except ValueError:
            self._send_json(403, {"error": "Forbidden path."})
            return

        if not target.is_file():
            self._send_json(404, {"error": "File not found."})
            return

        ext = target.suffix.lower()
        mime = MIME_OVERRIDES.get(ext) or mimetypes.guess_type(str(target))[0] or "application/octet-stream"
        data = target.read_bytes()

        self.send_response(200)
        self.send_header("Content-Type", mime)
        self.send_header("Content-Length", str(len(data)))
        self._send_security_headers()
        if ext in (".html", ".htm"):
            self.send_header("Content-Security-Policy", CSP_HEADER)
            self.send_header("Cache-Control", "no-store")
        elif ext == ".svg":
            self.send_header("Content-Security-Policy", CSP_HEADER)
            self.send_header("Cache-Control", "public, max-age=3600")
        else:
            self.send_header("Cache-Control", "public, max-age=3600")
        self.end_headers()
        if self.command != "HEAD":
            try:
                self.wfile.write(data)
            except (BrokenPipeError, ConnectionResetError):
                pass

    # --- shared subject resolution --------------------------------------------------

    def _resolve_view_subject_id(
        self, conn: sqlite3.Connection, viewer: Dict[str, Any], requested: Optional[int]
    ) -> int:
        if requested is None or int(requested) == int(viewer["id"]):
            return int(viewer["id"])
        target = int(requested)
        if not authz.can_view_progress(conn, viewer, target):
            raise ForbiddenError("You do not have permission to view this person's progress.")
        return target

    def _catalog(self, ctx: RequestContext, include_disabled: bool = False) -> Dict[str, Any]:
        return load_catalog(ctx.conn, packs_dir=ctx.packs_dir, include_disabled=include_disabled)

    def _catalog_for(
        self, ctx: RequestContext, subject_id: int, include_disabled: bool = False
    ) -> Dict[str, Any]:
        return catalog_for(
            ctx.conn,
            int(subject_id),
            packs_dir=ctx.packs_dir,
            include_disabled=include_disabled,
        )

    def _enriched_me_user(self, conn: sqlite3.Connection, user: Dict[str, Any]) -> Dict[str, Any]:
        out = dict(user)
        out["incoming_request_count"] = _count_incoming_requests(conn, int(user["id"]))
        visible = authz.visible_subject_ids(conn, user) - {int(user["id"])}
        if visible:
            placeholders = ",".join("?" for _ in visible)
            with DB_LOCK:
                row = conn.execute(
                    f"""
                    SELECT COUNT(*)
                    FROM placement_submissions p
                    JOIN users u ON u.id = p.learner_id
                    WHERE p.status = 'pending' AND u.archived_at IS NULL
                      AND p.learner_id IN ({placeholders})
                    """,
                    tuple(sorted(visible)),
                ).fetchone()
            out["pending_placements_count"] = int(row[0]) if row is not None else 0
        else:
            out["pending_placements_count"] = 0
        out["mfa_setup_recommended"] = bool(
            out.get("is_super_admin")
            and out.get("has_local_credentials")
            and not out.get("totp_enabled")
        )
        return out

    # --- Health, Themes & Auth ----------------------------------------------------

    def h_health(self, ctx: RequestContext) -> None:
        with DB_LOCK:
            ctx.conn.execute("SELECT 1").fetchone()
        self._send_json(200, {"ok": True})

    def h_themes(self, ctx: RequestContext) -> None:
        self._send_json(200, {"themes": discover_themes(self._public_dir() / "themes")})

    def h_bootstrap_status(self, ctx: RequestContext) -> None:
        with DB_LOCK:
            count = ctx.conn.execute("SELECT COUNT(*) FROM users").fetchone()[0]
        if count == 0:
            ensure_setup_token(ctx.conn, print_banner=True)
        providers = list_enabled_oidc_providers()
        self._send_json(
            200,
            {
                "needs_setup": count == 0,
                "oidc_enabled": bool(providers),
                "oidc_providers": providers,
                "local_auth_mode": get_local_auth_mode(),
            },
        )

    def h_bootstrap(self, ctx: RequestContext) -> None:
        body = self._read_json_body()
        user, token = bootstrap_super_admin(
            ctx.conn,
            setup_token=body.get("setup_token"),
            display_name=body.get("display_name") or body.get("name"),
            username=body.get("username"),
            password=body.get("password"),
            email=body.get("email"),
            client_ip=self._client_ip(),
        )
        self._req_user = user
        enriched = self._enriched_me_user(ctx.conn, user)
        self._send_json(
            201,
            {
                "user": enriched,
                "active_skill_count": 0,
                "default_view": compute_default_view(enriched, 0, 0),
                "mfa_setup_recommended": True,
                "must_change_password": False,
            },
            extra_headers=[self._session_cookie_header(token)],
        )

    def h_login(self, ctx: RequestContext) -> None:
        body = self._read_json_body()
        res = login_with_password(
            ctx.conn,
            username=body.get("username"),
            password=body.get("password"),
            client_ip=self._client_ip(),
        )
        if res.get("mfa_required"):
            self._send_json(200, {"mfa_required": True, "mfa_token": res["mfa_token"]})
            return
        revoke_session(ctx.conn, self._read_cookie_token())
        user = res["user"]
        token = res["session_token"]
        self._req_user = user
        enriched = self._enriched_me_user(ctx.conn, user)
        active_count = len(get_active_skill_ids(ctx.conn, user["id"]))
        self._send_json(
            200,
            {
                "user": enriched,
                "active_skill_count": active_count,
                "must_change_password": bool(enriched.get("must_change_password", False)),
                "mfa_setup_recommended": bool(res.get("mfa_setup_recommended", False)),
                "default_view": compute_default_view(
                    enriched, active_count, enriched["incoming_request_count"]
                ),
            },
            extra_headers=[self._session_cookie_header(token)],
        )

    def h_mfa_verify(self, ctx: RequestContext) -> None:
        body = self._read_json_body()
        user, token = verify_mfa_challenge(
            ctx.conn,
            mfa_token=body.get("mfa_token"),
            code=body.get("code"),
            client_ip=self._client_ip(),
        )
        revoke_session(ctx.conn, self._read_cookie_token())
        self._req_user = user
        enriched = self._enriched_me_user(ctx.conn, user)
        active_count = len(get_active_skill_ids(ctx.conn, user["id"]))
        self._send_json(
            200,
            {
                "user": enriched,
                "active_skill_count": active_count,
                "must_change_password": bool(enriched.get("must_change_password", False)),
                "mfa_setup_recommended": enriched["mfa_setup_recommended"],
                "default_view": compute_default_view(
                    enriched, active_count, enriched["incoming_request_count"]
                ),
            },
            extra_headers=[self._session_cookie_header(token)],
        )

    def h_oidc_login(self, ctx: RequestContext) -> None:
        raw_provider = ctx.params.get("provider")
        provider = raw_provider or "entra"
        binding = secrets.token_urlsafe(24)
        auth_url = start_oidc_login(
            ctx.conn,
            self._oidc_redirect_uri(raw_provider),
            provider=provider,
            browser_binding=binding,
        )
        self._send_redirect(auth_url, extra_headers=[self._oidc_state_cookie_header(binding)])

    def h_oidc_callback(self, ctx: RequestContext) -> None:
        raw_provider = ctx.params.get("provider")
        provider = raw_provider or "entra"
        clear_oidc = self._clear_oidc_state_cookie_headers()
        idp_error = (ctx.q("error") or "").strip()
        if idp_error:
            msg = urllib.parse.quote("Sign-in was cancelled or denied by your identity provider.")
            self._send_redirect(f"/?auth_error={msg}", extra_headers=clear_oidc)
            return
        code = ctx.q("code") or ""
        state = ctx.q("state") or ""
        binding = self._read_oidc_state_cookie()
        user, token = complete_oidc_callback(
            ctx.conn,
            code=code,
            state=state,
            redirect_uri=self._oidc_redirect_uri(raw_provider),
            provider=provider,
            browser_binding=binding,
        )
        revoke_session(ctx.conn, self._read_cookie_token())
        self._req_user = user
        self._send_redirect(
            "/",
            extra_headers=clear_oidc + [self._session_cookie_header(token)],
        )

    def h_logout(self, ctx: RequestContext) -> None:
        revoke_session(ctx.conn, self._read_cookie_token())
        self._send_json(200, {"ok": True}, extra_headers=self._clear_cookie_headers())

    def h_logout_all(self, ctx: RequestContext) -> None:
        user = ctx.user
        assert user is not None
        revoke_all_user_sessions(ctx.conn, user["id"])
        record_security_event(ctx.conn, "logout_all", actor_id=user["id"], subject_id=user["id"])
        self._send_json(200, {"ok": True}, extra_headers=self._clear_cookie_headers())

    def h_me(self, ctx: RequestContext) -> None:
        user = ctx.user
        assert user is not None
        enriched = self._enriched_me_user(ctx.conn, user)
        active_count = len(get_active_skill_ids(ctx.conn, user["id"]))
        self._send_json(
            200,
            {
                "user": enriched,
                "preferences": {
                    "themeId": enriched["themeId"],
                    "theme": enriched["theme"],
                    "accentColor": enriched["accentColor"],
                },
                "active_skill_count": active_count,
                "must_change_password": bool(enriched.get("must_change_password", False)),
                "mfa_setup_recommended": enriched["mfa_setup_recommended"],
                "default_view": compute_default_view(
                    enriched, active_count, enriched["incoming_request_count"]
                ),
                "pack_sync_allowed": is_pack_sync_allowed(),
            },
        )

    # --- Account Preferences & Security -------------------------------------------

    def h_me_preferences(self, ctx: RequestContext) -> None:
        user = ctx.user
        assert user is not None
        body = self._read_json_body()
        updated = update_user_preferences(
            ctx.conn,
            user["id"],
            theme_id=body.get("themeId", body.get("theme_id")),
            theme_mode=body.get("theme", body.get("theme_mode")),
            accent_color=body.get("accentColor", body.get("accent_color")),
        )
        self._send_json(
            200,
            {
                "user": updated,
                "preferences": {
                    "themeId": updated["themeId"],
                    "theme": updated["theme"],
                    "accentColor": updated["accentColor"],
                },
            },
        )

    def h_me_mentor_opt_in(self, ctx: RequestContext) -> None:
        user = ctx.user
        assert user is not None
        body = self._read_json_body()
        updated = set_mentor_listing_opt_in(ctx.conn, user["id"], body.get("opt_in"))
        self._send_json(
            200,
            {"user": updated, "mentor_listing_opt_in": updated["mentor_listing_opt_in"]},
        )

    def h_me_password(self, ctx: RequestContext) -> None:
        user = ctx.user
        assert user is not None
        body = self._read_json_body()
        change_own_password(
            ctx.conn,
            user["id"],
            current_password=body.get("current_password"),
            new_password=body.get("new_password"),
            keep_session_token=self._read_cookie_token(),
            client_ip=self._client_ip(),
        )
        self._send_json(200, {"ok": True})

    def h_me_totp_get(self, ctx: RequestContext) -> None:
        user = ctx.user
        assert user is not None
        if str(ctx.q("setup") or "").lower() in ("1", "true", "yes"):
            self._send_json(200, begin_totp_setup(ctx.conn, user["id"]))
            return
        self._send_json(200, {"totp_enabled": bool(user.get("totp_enabled"))})

    def h_me_totp_enable(self, ctx: RequestContext) -> None:
        user = ctx.user
        assert user is not None
        body = self._read_json_body()
        codes = enable_totp(
            ctx.conn,
            user["id"],
            body.get("secret"),
            body.get("code"),
            keep_session_token=self._read_cookie_token(),
            client_ip=self._client_ip(),
        )
        self._send_json(200, {"ok": True, "totp_enabled": True, "recovery_codes": codes})

    def h_me_totp_disable(self, ctx: RequestContext) -> None:
        user = ctx.user
        assert user is not None
        body = self._read_json_body()
        disable_totp(
            ctx.conn,
            user["id"],
            body.get("password"),
            body.get("code"),
            client_ip=self._client_ip(),
        )
        self._send_json(200, {"ok": True, "totp_enabled": False})

    # --- Learner State, Team, Search, Sign-Off Requests & Endorsements ------------

    def h_state(self, ctx: RequestContext) -> None:
        user = ctx.user
        assert user is not None
        target_id = self._resolve_view_subject_id(
            ctx.conn, user, _parse_optional_int(ctx.q("learner_id"), "learner_id")
        )
        state = build_learner_state(
            ctx.conn,
            target_id,
            self._catalog_for(ctx, target_id),
            viewer=user,
            include_approvers=True,
        )
        self._send_json(200, state)

    def h_team(self, ctx: RequestContext) -> None:
        user = ctx.user
        assert user is not None
        root_id = _parse_optional_int(ctx.q("root"), "root")
        effective_root = root_id if root_id is not None else int(user["id"])
        if effective_root not in authz.visible_subject_ids(ctx.conn, user):
            raise ForbiddenError("You do not have permission to view this team subtree.")
        team_data = build_team_view(
            ctx.conn,
            user,
            root_id,
            self._catalog_for(ctx, effective_root),
            catalog_resolver=lambda sid: self._catalog_for(ctx, sid),
        )
        self._send_json(200, team_data)

    def h_people_search(self, ctx: RequestContext) -> None:
        user = ctx.user
        assert user is not None
        scope = ctx.q("scope") or "subtree"
        q = ctx.q("q") or ""
        skill_id = ctx.q("skill_id")
        limit = _parse_optional_int(ctx.q("limit"), "limit") or 25
        managers_only = str(ctx.q("managers_only") or "").strip().lower() in ("1", "true", "yes")
        assignable_only = str(ctx.q("assignable_only") or "").strip().lower() in ("1", "true", "yes")
        cat = self._catalog_for(ctx, user["id"]) if scope.strip().lower() == "mentors" else None
        people = search_people(
            ctx.conn,
            user,
            query=q,
            scope=scope,
            skill_id=skill_id,
            catalog=cat,
            limit=limit,
            managers_only=managers_only,
            assignable_only=assignable_only,
        )
        self._send_json(200, {"people": people})

    def h_celebrations_ack(self, ctx: RequestContext) -> None:
        user = ctx.user
        assert user is not None
        body = self._read_json_body()
        scope = str(body.get("scope") or "both").strip().lower()
        source_ids = body.get("source_skill_ids")
        if source_ids is not None and not isinstance(source_ids, list):
            raise ValidationError("source_skill_ids must be a list of skill IDs.")
        celebrations = acknowledge_celebrations(
            ctx.conn,
            user["id"],
            self._catalog_for(ctx, user["id"]),
            scope=scope,
            source_skill_ids=source_ids,
        )
        self._send_json(200, {"celebrations": celebrations})

    def h_active_toggle(self, ctx: RequestContext) -> None:
        user = ctx.user
        assert user is not None
        body = self._read_json_body()
        active_ids, is_active = toggle_active_skill(
            ctx.conn, user["id"], body.get("skill_id", ""), catalog=self._catalog_for(ctx, user["id"])
        )
        self._send_json(200, {"active_skill_ids": active_ids, "is_active": is_active})

    def h_me_trees(self, ctx: RequestContext) -> None:
        user = ctx.user
        assert user is not None
        body = self._read_json_body()
        req_lid = _parse_optional_int(body.get("learner_id"), "learner_id")
        if req_lid is not None and int(req_lid) != int(user["id"]):
            target_id = int(req_lid)
            if not (user.get("is_super_admin") or user["id"] in get_ancestor_ids(ctx.conn, target_id)):
                raise ForbiddenError("Only a Line Manager or Org Admin can update another person's visible trees.")
            with DB_LOCK:
                t_row = ctx.conn.execute("SELECT archived_at FROM users WHERE id = ?", (target_id,)).fetchone()
            if t_row is None or t_row["archived_at"] is not None:
                raise ForbiddenError("Cannot update visible trees for an archived or unavailable account.")
        else:
            target_id = int(user["id"])
        result = set_user_tree_visibility(
            ctx.conn,
            target_id,
            body.get("tree_id", ""),
            body.get("visible"),
            catalog=self._catalog_for(ctx, target_id),
        )
        self._send_json(200, result)

    def h_endorse(self, ctx: RequestContext) -> None:
        user = ctx.user
        assert user is not None
        body = self._read_json_body()
        if body.get("learner_id") is None:
            raise ValidationError("learner_id is required.")
        target_learner_id = _parse_int_param(body.get("learner_id"), "learner_id")
        skill_id = body.get("skill_id", "")
        if not isinstance(skill_id, str) or not skill_id.strip():
            raise ValidationError("skill_id is required.")
        sid = skill_id.strip()
        level_x2 = level_to_x2(body.get("level"), allow_zero=False)
        authz.require_endorse_pre_catalog(ctx.conn, user, target_learner_id, sid, level_x2)

        catalog = self._catalog_for(ctx, target_learner_id)
        endorsement = grant_endorsement(
            ctx.conn, target_learner_id, sid, body.get("level"), user["id"], catalog
        )
        can_view_full = authz.can_view_progress(ctx.conn, user, target_learner_id)
        if can_view_full:
            state = build_learner_state(
                ctx.conn,
                target_learner_id,
                catalog,
                viewer=user,
                include_approvers=True,
            )
            updated_skill = next((s for s in state["skills"] if s["id"] == sid), None)
            resp: Dict[str, Any] = {
                "endorsement": endorsement,
                "skill": updated_skill,
            }
            if "progress_summary" in state:
                resp["progress_summary"] = state["progress_summary"]
        else:
            # Peer Mentor without full tree visibility: return only minimal single-skill confirmation
            # (zero manager history, unmet prerequisites, active pins, or other-peer metadata).
            resp = {
                "endorsement": endorsement,
                "skill": {
                    "id": sid,
                },
            }
        self._send_json(201, resp)

    def h_signoff_create(self, ctx: RequestContext) -> None:
        user = ctx.user
        assert user is not None
        body = self._read_json_body()
        req = create_signoff_request(
            ctx.conn,
            learner_id=user["id"],
            skill_id=body.get("skill_id"),
            target_level=body.get("target_level"),
            approver_id=body.get("approver_id"),
            catalog=self._catalog_for(ctx, user["id"]),
        )
        self._send_json(201, {"request": req})

    def h_signoff_list(self, ctx: RequestContext) -> None:
        user = ctx.user
        assert user is not None
        self._send_json(
            200,
            list_signoff_requests(
                ctx.conn,
                user["id"],
                self._catalog_for(ctx, user["id"]),
                catalog_resolver=lambda sid: self._catalog_for(ctx, sid),
            ),
        )

    def h_signoff_resolve(self, ctx: RequestContext) -> None:
        user = ctx.user
        assert user is not None
        body = self._read_json_body()
        rid = ctx.params["request_id"]
        with DB_LOCK:
            sr_row = ctx.conn.execute(
                "SELECT learner_id FROM signoff_requests WHERE id = ?", (int(rid),)
            ).fetchone()
        subject_id = int(sr_row["learner_id"]) if sr_row is not None else int(user["id"])
        res = resolve_signoff_request(
            ctx.conn,
            request_id=rid,
            actor_id=user["id"],
            action=body.get("action"),
            catalog=self._catalog_for(ctx, subject_id),
            level=body.get("level"),
        )
        self._send_json(200, res)

    def h_signoff_cancel(self, ctx: RequestContext) -> None:
        user = ctx.user
        assert user is not None
        res = cancel_signoff_request(ctx.conn, ctx.params["request_id"], user["id"])
        self._send_json(200, res)

    # --- Knowledge Checks ---------------------------------------------------------

    def h_quiz_get(self, ctx: RequestContext) -> None:
        user = ctx.user
        assert user is not None
        domain_id = ctx.params["domain_id"]
        target_id = self._resolve_view_subject_id(
            ctx.conn, user, _parse_optional_int(ctx.q("learner_id"), "learner_id")
        )
        catalog = self._catalog_for(ctx, target_id)
        if domain_id not in catalog.get("domains", {}):
            raise NotFoundError(f"Domain '{domain_id}' not found.")
        quiz = catalog.get("quizzes", {}).get(domain_id)
        if quiz is None:
            raise NotFoundError(f"No placement quiz found for domain '{domain_id}'.")
        payload = dict(quiz)
        payload["schema_version"] = get_quiz_schema_version(quiz)
        payload["max_level"] = 2.0
        payload["latest_submission"] = get_latest_placement_submission(ctx.conn, target_id, domain_id)
        self._send_json(200, payload)

    def h_quiz_submit(self, ctx: RequestContext) -> None:
        user = ctx.user
        assert user is not None
        domain_id = ctx.params["domain_id"]
        body = self._read_json_body()

        req_learner = body.get("learner_id")
        if req_learner is not None:
            target_learner_id = _parse_int_param(req_learner, "learner_id")
            if target_learner_id != int(user["id"]) and not (
                user.get("is_super_admin") or user["id"] in get_ancestor_ids(ctx.conn, target_learner_id)
            ):
                raise ForbiddenError(
                    "Only the member, their Line Manager, or an Org Admin can submit a knowledge check."
                )
        else:
            target_learner_id = int(user["id"])

        confirm_immediately = bool(body.get("confirm_immediately", False))
        confirmed_by_id: Optional[int] = user["id"] if confirm_immediately else None

        catalog = self._catalog_for(ctx, target_learner_id)
        sub = submit_placement_quiz(
            ctx.conn,
            target_learner_id,
            domain_id,
            body.get("proposals"),
            catalog,
            confirmed_by_admin_id=confirmed_by_id,
        )
        if confirmed_by_id is None:
            self._send_json(201, {"submission": sub, "confirmed": False})
            return
        endorsed_count = sum(1 for p in sub["proposals"] if float(p.get("proposed_level", 0.0)) > 0.0)
        state = build_learner_state(
            ctx.conn, target_learner_id, catalog, viewer=user, include_approvers=False
        )
        resp: Dict[str, Any] = {
            "submission": sub,
            "confirmed": True,
            "endorsed_count": endorsed_count,
        }
        if "progress_summary" in state:
            resp["progress_summary"] = state["progress_summary"]
        self._send_json(201, resp)

    def h_placements_list(self, ctx: RequestContext) -> None:
        user = ctx.user
        assert user is not None
        self._send_json(
            200,
            {
                "placements": list_pending_placements(
                    ctx.conn,
                    self._catalog_for(ctx, user["id"]),
                    viewer=user,
                    catalog_resolver=lambda sid: self._catalog_for(ctx, sid),
                )
            },
        )

    def h_placement_review(self, ctx: RequestContext) -> None:
        user = ctx.user
        assert user is not None
        body = self._read_json_body()
        sub_id = ctx.params["submission_id"]
        with DB_LOCK:
            ps_row = ctx.conn.execute(
                "SELECT learner_id FROM placement_submissions WHERE id = ?", (int(sub_id),)
            ).fetchone()
        subject_id = int(ps_row["learner_id"]) if ps_row is not None else int(user["id"])
        res = review_placement_submission(
            ctx.conn,
            sub_id,
            user["id"],
            body.get("decisions"),
            self._catalog_for(ctx, subject_id),
        )
        self._send_json(200, res)

    # --- Super Admin: Backup, Users, Grants, Audit & Rollbacks --------------------

    def h_backup(self, ctx: RequestContext) -> None:
        admin = ctx.user
        assert admin is not None
        zip_bytes, filename, manifest = self._build_admin_backup_zip()
        record_security_event(
            ctx.conn,
            "backup_exported",
            actor_id=admin["id"],
            meta={"encrypted": bool(manifest.get("encrypted"))},
        )
        self._send_binary(
            200,
            zip_bytes,
            "application/zip",
            extra_headers=[("Content-Disposition", f'attachment; filename="{filename}"')],
        )

    def h_users_list(self, ctx: RequestContext) -> None:
        self._send_json(200, {"users": list_admin_users_with_stats(ctx.conn)})

    def h_users_create(self, ctx: RequestContext) -> None:
        admin = ctx.user
        assert admin is not None
        body = self._read_json_body()
        created = create_user(
            ctx.conn,
            display_name=body.get("display_name") if "display_name" in body else body.get("name"),
            email=body.get("email"),
            job_title=body.get("job_title", ""),
            manager_id=body.get("manager_id"),
            is_super_admin=body.get("is_super_admin", False),
            can_author_curricula=body.get("can_author_curricula", False),
            mentor_listing_opt_in=body.get("mentor_listing_opt_in", False),
            username=body.get("username"),
            password=body.get("password"),
            must_change=body.get("must_change", False),
            actor_id=admin["id"],
        )
        self._send_json(201, {"user": created})

    def h_users_import_csv(self, ctx: RequestContext) -> None:
        admin = ctx.user
        assert admin is not None
        body = self._read_json_body()
        res = import_users_csv(ctx.conn, body.get("csv_text"), actor_id=admin["id"])
        self._send_json(200, res)

    def h_users_update(self, ctx: RequestContext) -> None:
        admin = ctx.user
        assert admin is not None
        body = self._read_json_body()
        display_name = (
            body["display_name"]
            if "display_name" in body
            else (body["name"] if "name" in body else _UNSET)
        )
        updated = update_user(
            ctx.conn,
            ctx.params["user_id"],
            display_name=display_name,
            email=body["email"] if "email" in body else _UNSET,
            job_title=body["job_title"] if "job_title" in body else _UNSET,
            manager_id=body["manager_id"] if "manager_id" in body else _UNSET,
            is_super_admin=body["is_super_admin"] if "is_super_admin" in body else _UNSET,
            can_author_curricula=body["can_author_curricula"] if "can_author_curricula" in body else _UNSET,
            mentor_listing_opt_in=body["mentor_listing_opt_in"] if "mentor_listing_opt_in" in body else _UNSET,
            username=body["username"] if "username" in body else _UNSET,
            password=body["password"] if "password" in body else _UNSET,
            must_change=body["must_change"] if "must_change" in body else _UNSET,
            actor_id=admin["id"],
        )
        self._send_json(200, {"user": updated})

    def h_users_archive(self, ctx: RequestContext) -> None:
        admin = ctx.user
        assert admin is not None
        archived = archive_user(ctx.conn, ctx.params["user_id"], admin["id"])
        self._send_json(200, {"ok": True, "archived": True, "user": archived})

    def h_users_restore(self, ctx: RequestContext) -> None:
        admin = ctx.user
        assert admin is not None
        restored = restore_user(ctx.conn, ctx.params["user_id"], actor_id=admin["id"])
        self._send_json(200, {"ok": True, "user": restored})

    def h_users_purge(self, ctx: RequestContext) -> None:
        admin = ctx.user
        assert admin is not None
        res = purge_archived_user(ctx.conn, ctx.params["user_id"], actor_id=admin["id"])
        self._send_json(200, res)

    def h_grants_list(self, ctx: RequestContext) -> None:
        self._send_json(200, {"grants": list_visibility_grants(ctx.conn)})

    def h_grants_create(self, ctx: RequestContext) -> None:
        admin = ctx.user
        assert admin is not None
        body = self._read_json_body()
        grant = create_visibility_grant(
            ctx.conn,
            viewer_id=body.get("viewer_id"),
            subject_root_id=body.get("subject_root_id"),
            include_subtree=body.get("include_subtree", True),
            granted_by=admin["id"],
            expires_at=body.get("expires_at"),
            expires_days=body.get("expires_days"),
        )
        self._send_json(201, {"grant": grant})

    def h_grants_revoke(self, ctx: RequestContext) -> None:
        admin = ctx.user
        assert admin is not None
        res = revoke_visibility_grant(ctx.conn, ctx.params["grant_id"], actor_id=admin["id"])
        self._send_json(200, res)

    def h_security_events(self, ctx: RequestContext) -> None:
        limit = _parse_optional_int(ctx.q("limit"), "limit") or 200
        self._send_json(200, {"events": list_security_events(ctx.conn, limit=limit)})

    def h_audit(self, ctx: RequestContext) -> None:
        inc_raw = ctx.q("include_revoked")
        include_revoked = str(inc_raw if inc_raw is not None else "1").lower() not in ("0", "false", "no")
        audit = get_audit_log(
            ctx.conn,
            approver_id=_parse_optional_int(ctx.q("approver_id"), "approver_id"),
            learner_id=_parse_optional_int(ctx.q("learner_id"), "learner_id"),
            skill_id=ctx.q("skill_id"),
            include_revoked=include_revoked,
        )
        self._send_json(200, audit)

    def h_rollback_preview(self, ctx: RequestContext) -> None:
        body = self._read_json_body()
        preview = preview_rollback(
            ctx.conn,
            mode=body.get("mode", ""),
            target_approver_a=body.get("target_approver_a"),
            target_approver_b=body.get("target_approver_b"),
            skill_id=body.get("skill_id"),
            since_ts=body.get("since_ts"),
            until_ts=body.get("until_ts"),
            catalog=self._catalog(ctx),
        )
        self._send_json(200, preview)

    def h_rollback_commit(self, ctx: RequestContext) -> None:
        admin = ctx.user
        assert admin is not None
        body = self._read_json_body()
        res = commit_rollback(
            ctx.conn,
            admin_id=admin["id"],
            mode=body.get("mode", ""),
            target_approver_a=body.get("target_approver_a"),
            target_approver_b=body.get("target_approver_b"),
            skill_id=body.get("skill_id"),
            since_ts=body.get("since_ts"),
            until_ts=body.get("until_ts"),
            reason=body.get("reason", ""),
            endorsement_ids=body.get("endorsement_ids"),
        )
        self._send_json(201, res)

    def h_rollback_undo(self, ctx: RequestContext) -> None:
        admin = ctx.user
        assert admin is not None
        self._send_json(200, undo_rollback(ctx.conn, ctx.params["batch_id"], admin["id"]))

    # --- Curriculum Authors: Customization & GitHub Sync --------------------------

    def h_curriculum(self, ctx: RequestContext) -> None:
        self._send_json(200, self._catalog(ctx, include_disabled=True))

    def h_curriculum_override(self, ctx: RequestContext) -> None:
        body = self._read_json_body()
        override_data = (
            {}
            if ("override_data" in body and body["override_data"] is None)
            else body.get("override_data")
        )
        extra_kwargs: Dict[str, Any] = {"packs_dir": ctx.packs_dir} if ctx.packs_dir is not None else {}
        saved = save_override(
            ctx.conn,
            entity_type=body.get("entity_type", ""),
            entity_id=body.get("entity_id", ""),
            pack_id=body.get("pack_id", ""),
            disabled=body.get("disabled"),
            override_data=override_data,
            base_hash=body.get("base_hash"),
            **extra_kwargs,
        )
        self._send_json(200, {"override": saved})

    def h_custom_skill(self, ctx: RequestContext) -> None:
        body = self._read_json_body()
        created = create_custom_skill(
            ctx.conn,
            domain_id=body.get("domain_id", ""),
            name=body.get("name", ""),
            summary=body.get("summary", ""),
            unlock_rules=body.get("unlock_rules"),
            scale=body.get("scale"),
            packs_dir=ctx.packs_dir,
            skill_type=body.get("skill_type"),
            resources=body.get("resources"),
            work_context=body.get("work_context"),
            peer_mentorable=body.get("peer_mentorable"),
            experience_level=body.get("experience_level"),
        )
        self._send_json(201, {"skill": created})

    def h_sync_sources_list(self, ctx: RequestContext) -> None:
        self._send_json(
            200,
            {
                "sources": list_pack_sources(ctx.conn),
                "pack_sync_allowed": is_pack_sync_allowed(),
            },
        )

    def h_sync_sources_save(self, ctx: RequestContext) -> None:
        body = self._read_json_body()
        saved = save_pack_source(
            ctx.conn,
            pack_id=body.get("pack_id", ""),
            repo_url=body.get("repo_url", ""),
            branch=body.get("branch", "main"),
            subpath=body.get("subpath", ""),
        )
        self._send_json(200, {"source": saved})

    def h_sync_check_all(self, ctx: RequestContext) -> None:
        self._send_json(200, check_all_github_syncs(ctx.conn, packs_dir=ctx.packs_dir))

    def h_sync_check(self, ctx: RequestContext) -> None:
        body = self._read_json_body()
        report = check_github_sync(
            ctx.conn,
            pack_id=body.get("pack_id"),
            repo_url=body.get("repo_url"),
            branch=body.get("branch", "main"),
            subpath=body.get("subpath", ""),
            packs_dir=ctx.packs_dir,
        )
        self._send_json(200, report)

    def h_sync_apply(self, ctx: RequestContext) -> None:
        body = self._read_json_body()
        raw_resolutions = body.get("resolutions")
        if raw_resolutions is None:
            resolutions: Dict[str, str] = {}
        elif isinstance(raw_resolutions, dict):
            resolutions = raw_resolutions
        else:
            raise ValidationError("resolutions must be an object.")
        res = apply_github_sync(
            ctx.conn,
            sync_token=body.get("sync_token", ""),
            resolutions=resolutions,
            packs_dir=ctx.packs_dir,
        )
        self._send_json(200, res)

    def h_packs_toggle(self, ctx: RequestContext) -> None:
        body = self._read_json_body()
        res = set_pack_disabled(
            ctx.conn,
            pack_id=body.get("pack_id", ""),
            disabled=bool(body.get("disabled", False)),
            cascade=bool(body.get("cascade", False)),
            packs_dir=ctx.packs_dir,
        )
        self._send_json(200, res)

    def h_packs_remove(self, ctx: RequestContext) -> None:
        body = self._read_json_body()
        res = remove_pack(
            ctx.conn,
            pack_id=body.get("pack_id", ""),
            cascade=bool(body.get("cascade", False)),
            packs_dir=ctx.packs_dir,
        )
        self._send_json(200, res)

    def h_sync_inspect_repo(self, ctx: RequestContext) -> None:
        body = self._read_json_body()
        res = inspect_github_repo(
            ctx.conn,
            repo_url=body.get("repo_url", ""),
            branch=body.get("branch", "main"),
            subpath=body.get("subpath", ""),
            packs_dir=ctx.packs_dir,
        )
        self._send_json(200, res)

    def h_sync_install_packs(self, ctx: RequestContext) -> None:
        body = self._read_json_body()
        res = install_packs_from_session(
            ctx.conn,
            session_token=body.get("session_token", ""),
            pack_ids=body.get("pack_ids") or [],
            packs_dir=ctx.packs_dir,
        )
        self._send_json(201, res)

    # --- M4: DB-Stored Packs, Immutable Individual Clones, Assignments & Import ---

    def h_db_packs_list(self, ctx: RequestContext) -> None:
        user = ctx.user
        assert user is not None
        packs_list = list_db_packs(
            ctx.conn,
            user,
            scope=ctx.q("scope"),
            owner_user_id=_parse_optional_int(ctx.q("owner_user_id"), "owner_user_id"),
        )
        self._send_json(200, {"packs": packs_list})

    def h_db_packs_create(self, ctx: RequestContext) -> None:
        user = ctx.user
        assert user is not None
        body = self._read_json_body()
        pack = create_db_pack(ctx.conn, user, body, packs_dir=ctx.packs_dir)
        self._send_json(201, {"pack": pack})

    def h_db_packs_get(self, ctx: RequestContext) -> None:
        user = ctx.user
        assert user is not None
        pack = get_db_pack(ctx.conn, user, ctx.params["pack_id"])
        self._send_json(200, {"pack": pack})

    def h_db_packs_update(self, ctx: RequestContext) -> None:
        user = ctx.user
        assert user is not None
        body = self._read_json_body()
        hdrs = getattr(self, "headers", None)
        exp_rev = (
            body.get("expected_revision")
            if "expected_revision" in body
            else _parse_if_match_revision(hdrs.get("If-Match") if hdrs is not None else None)
        )
        pack = update_db_pack(
            ctx.conn,
            user,
            ctx.params["pack_id"],
            body,
            expected_revision=exp_rev,
        )
        self._send_json(200, {"pack": pack})

    def h_db_packs_delete(self, ctx: RequestContext) -> None:
        user = ctx.user
        assert user is not None
        body = self._read_json_body()
        hdrs = getattr(self, "headers", None)
        if "expected_revision" in body:
            exp_rev: Any = body.get("expected_revision")
        elif ctx.q("expected_revision") is not None:
            exp_rev = _parse_int_param(ctx.q("expected_revision"), "expected_revision")
        else:
            exp_rev = _parse_if_match_revision(hdrs.get("If-Match") if hdrs is not None else None)
        res = delete_db_pack(ctx.conn, user, ctx.params["pack_id"], expected_revision=exp_rev)
        self._send_json(200, res)

    def h_db_packs_entity_upsert(self, ctx: RequestContext) -> None:
        user = ctx.user
        assert user is not None
        body = self._read_json_body()
        hdrs = getattr(self, "headers", None)
        exp_rev = (
            body.get("expected_revision")
            if "expected_revision" in body
            else _parse_if_match_revision(hdrs.get("If-Match") if hdrs is not None else None)
        )
        res = upsert_db_pack_entity(
            ctx.conn,
            user,
            ctx.params["pack_id"],
            entity_type=body.get("entity_type", ""),
            entity_id=body.get("entity_id", ""),
            payload=body.get("payload"),
            expected_revision=exp_rev,
            disabled=bool(body.get("disabled", False)),
            packs_dir=ctx.packs_dir,
        )
        self._send_json(200, res)

    def h_db_packs_clone_skill(self, ctx: RequestContext) -> None:
        user = ctx.user
        assert user is not None
        body = self._read_json_body()
        hdrs = getattr(self, "headers", None)
        exp_rev = (
            body.get("expected_revision")
            if "expected_revision" in body
            else _parse_if_match_revision(hdrs.get("If-Match") if hdrs is not None else None)
        )
        res = clone_skill_to_individual_pack(
            ctx.conn,
            user,
            owner_user_id=body.get("owner_user_id"),
            source_skill_id=body.get("source_skill_id", ""),
            pack_id=body.get("pack_id"),
            overrides=body.get("overrides"),
            expected_revision=exp_rev,
            packs_dir=ctx.packs_dir,
        )
        self._send_json(201, res)

    def h_assignments_list(self, ctx: RequestContext) -> None:
        user = ctx.user
        assert user is not None
        include_revoked = str(ctx.q("include_revoked") or "").strip().lower() in ("1", "true", "yes")
        items = list_assignments(
            ctx.conn,
            user,
            pack_id=ctx.q("pack_id"),
            include_revoked=include_revoked,
        )
        self._send_json(200, {"assignments": items})

    def h_assignments_create(self, ctx: RequestContext) -> None:
        user = ctx.user
        assert user is not None
        body = self._read_json_body()
        if "target_user_ids" in body and body.get("target_user_ids") is not None:
            created_list = create_assignments_batch(
                ctx.conn,
                user,
                pack_id=body.get("pack_id", ""),
                target_type=body.get("target_type", ""),
                target_user_ids=body.get("target_user_ids"),
            )
            self._send_json(201, {"assignments": created_list})
            return
        created = create_assignment(
            ctx.conn,
            user,
            pack_id=body.get("pack_id", ""),
            target_type=body.get("target_type", ""),
            target_user_id=body.get("target_user_id"),
        )
        self._send_json(201, {"assignment": created, "assignments": [created]})

    def h_assignments_revoke(self, ctx: RequestContext) -> None:
        user = ctx.user
        assert user is not None
        revoked = revoke_assignment(ctx.conn, user, ctx.params["assignment_id"])
        self._send_json(200, {"assignment": revoked})

    def h_curricula_import(self, ctx: RequestContext) -> None:
        user = ctx.user
        assert user is not None
        body = self._read_json_body()
        if "expected_revision" not in body:
            hdrs = getattr(self, "headers", None)
            hdr_rev = _parse_if_match_revision(hdrs.get("If-Match") if hdrs is not None else None)
            if hdr_rev is not None:
                body = dict(body, expected_revision=hdr_rev)
        res = validate_and_import_bundle(ctx.conn, user, body, packs_dir=ctx.packs_dir)
        status = 201 if res.get("committed") and res.get("preview", {}).get("action") == "create" else 200
        self._send_json(status, res)


# Backward-compatible aliases for pre-fork imports (tests, scripts, embedders).
LifeCurriculumServer = WorkCurriculumServer
LifeCurriculumHandler = WorkCurriculumHandler


def _validate_route_table() -> None:
    """Fail fast at import if a route names a missing handler or duplicates a (method, pattern)."""
    seen: set = set()
    for route in ROUTES:
        key = (route.method, route.template)
        if key in seen:
            raise RuntimeError(f"Duplicate route: {route.method} {route.template}")
        seen.add(key)
        if not callable(getattr(WorkCurriculumHandler, route.handler, None)):
            raise RuntimeError(f"Route {route.method} {route.template} names missing handler {route.handler}")
        if route.auth not in (AUTH_PUBLIC, AUTH_SESSION, AUTH_CURRICULUM, AUTH_ADMIN):
            raise RuntimeError(f"Route {route.method} {route.template} has unknown auth policy {route.auth!r}")


_validate_route_table()


def run_server(
    host: Optional[str] = None,
    port: Optional[int] = None,
    db_path: Optional[Path] = None,
    public_dir: Path = PUBLIC_DIR,
    packs_dir: Optional[Path] = None,
) -> None:
    validate_runtime_security_config()
    bind_host = host or os.environ.get("HOST", "0.0.0.0")
    bind_port = port if port is not None else int(os.environ.get("PORT", "8080"))
    conn = init_db(get_connection(db_path))
    ensure_setup_token(conn, print_banner=True)
    httpd = WorkCurriculumServer(
        (bind_host, bind_port),
        WorkCurriculumHandler,
        conn=conn,
        public_dir=public_dir,
        packs_dir=packs_dir,
    )

    def _handle_sigterm(_signum: int, _frame: Any) -> None:
        threading.Thread(target=httpd.shutdown, daemon=True).start()

    prev_sigterm = None
    if threading.current_thread() is threading.main_thread() and hasattr(signal, "SIGTERM"):
        prev_sigterm = signal.signal(signal.SIGTERM, _handle_sigterm)

    backup_scheduler = BackupScheduler.from_env(conn, packs_dir=packs_dir)
    if backup_scheduler is not None:
        backup_scheduler.start()

    log_event(
        "server_start",
        host=bind_host,
        port=bind_port,
        max_concurrent_requests=httpd.max_concurrent_requests,
        encrypted=is_connection_encrypted(conn),
        backup_scheduler_enabled=backup_scheduler is not None,
        pack_sync_allowed=is_pack_sync_allowed(),
    )
    print(f"WorkCurriculum listening on http://{bind_host}:{bind_port}", flush=True)
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        if prev_sigterm is not None:
            signal.signal(signal.SIGTERM, prev_sigterm)
        if backup_scheduler is not None:
            backup_scheduler.stop()
        httpd.server_close()
        with DB_LOCK:
            try:
                conn.execute("PRAGMA wal_checkpoint(TRUNCATE);")
            except DB_ERRORS:
                pass
            try:
                conn.close()
            except DB_ERRORS:
                pass
        log_event("server_stop")


if __name__ == "__main__":
    run_server()
