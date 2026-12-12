"""WorkCurriculum HTTP server (Python 3 stdlib ThreadingHTTPServer).

Routing is a declarative table of `Route(method, pattern, handler, policy)` entries.
Each route's `policy` declares its authentication requirement (`public`, `session`,
`admin`) and is enforced centrally before the handler runs, so Phase 1's
`lc_engine/authz.py` can hang subject-scoped, deny-by-default checks off the same
metadata instead of scattered `role == "admin"` branches.
"""

from __future__ import annotations

import io
import json
import mimetypes
import os
import re
import shutil
import signal
import sqlite3
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.parse
import zipfile
from dataclasses import dataclass, field
from datetime import datetime, timezone
from http.cookies import SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Pattern, Tuple

from lc_engine.auth import (
    SESSION_COOKIE_NAME,
    SESSION_TTL_DAYS,
    AppError,
    AuthError,
    ForbiddenError,
    NotFoundError,
    RateLimitError,
    UnsupportedMediaTypeError,
    ValidationError,
    bootstrap_admin,
    create_user,
    delete_user,
    get_bootstrap_status,
    get_session_user,
    login_user,
    logout_session,
    restore_user,
    update_user,
    update_user_preferences,
    verify_user_pin,
)
from lc_engine.db import DB_LOCK, get_connection, init_db
from lc_engine.graph import get_quiz_schema_version
from lc_engine.ledger import (
    acknowledge_celebrations,
    build_learner_state,
    commit_rollback,
    get_active_skill_ids,
    get_audit_log,
    get_latest_placement_submission,
    grant_endorsement,
    list_admin_users_with_stats,
    list_pending_placements,
    preview_rollback,
    review_placement_submission,
    set_user_tree_visibility,
    submit_placement_quiz,
    toggle_active_skill,
    undo_rollback,
)
from lc_engine.logging_setup import log_access, log_event, log_exception, new_request_id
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
    "frame-ancestors 'self'"
)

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
    """Auto-discover public/themes/*/theme.json matching HeyJournal contract."""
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


def compute_default_view(user: Dict[str, Any], active_skill_count: int) -> str:
    if user.get("role") == "admin":
        return "admin"
    return "home" if active_skill_count > 0 else "tree"


def _parse_int_param(value: Any, name: str) -> int:
    try:
        return int(value)
    except (TypeError, ValueError) as exc:
        raise ValidationError(f"Invalid integer for {name}.") from exc


def _parse_optional_int(value: Optional[str], name: str) -> Optional[int]:
    if value is None or str(value).strip() == "":
        return None
    return _parse_int_param(value, name)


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
AUTH_ADMIN = "admin"

_PARAM_RE = re.compile(r"\{([a-z_][a-z0-9_]*)(?::(int|str))?\}")


@dataclass(frozen=True)
class Route:
    """One API endpoint: `(method, pattern, handler, policy)`.

    `pattern` is the loggable route template (`/api/admin/users/{user_id:int}`); the
    access log records `template` (converters stripped), never the raw path.
    `policy` is declarative metadata: `auth` is enforced centrally today; Phase 1's
    `authz.py` will add subject scoping (e.g. `subject_from`) on the same dict.
    """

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
    # --- Health, Auth & Themes ---
    _r("GET", "/api/health", "h_health", AUTH_PUBLIC),
    _r("GET", "/api/themes", "h_themes", AUTH_PUBLIC),
    _r("GET", "/api/auth/bootstrap-status", "h_bootstrap_status", AUTH_PUBLIC),
    _r("POST", "/api/auth/bootstrap", "h_bootstrap", AUTH_PUBLIC),
    _r("POST", "/api/auth/login", "h_login", AUTH_PUBLIC),
    _r("POST", "/api/auth/logout", "h_logout", AUTH_PUBLIC),
    _r("GET", "/api/auth/me", "h_me", AUTH_SESSION),
    _r("PUT", "/api/me/preferences", "h_me_preferences", AUTH_SESSION),
    # --- Learner State, Focus Skills & Endorsements ---
    _r("GET", "/api/state", "h_state", AUTH_SESSION, subject_from="query:learner_id"),
    _r("POST", "/api/me/celebrations/ack", "h_celebrations_ack", AUTH_SESSION),
    _r("POST", "/api/active-skills/toggle", "h_active_toggle", AUTH_SESSION),
    _r("PUT", "/api/me/trees", "h_me_trees", AUTH_SESSION, subject_from="body:learner_id"),
    _r("POST", "/api/endorsements", "h_endorse", AUTH_SESSION, subject_from="body:learner_id"),
    # --- Knowledge Checks (Placement Quizzes, strict 2.0 cap) ---
    _r("GET", "/api/domains/{domain_id}/quiz", "h_quiz_get", AUTH_SESSION, subject_from="query:learner_id"),
    _r("POST", "/api/domains/{domain_id}/quiz/submit", "h_quiz_submit", AUTH_SESSION, subject_from="body:learner_id"),
    _r("GET", "/api/admin/placements", "h_placements_list", AUTH_ADMIN),
    _r("POST", "/api/admin/placements/{submission_id:int}/review", "h_placement_review", AUTH_ADMIN),
    # --- Admin: Backup & Users ---
    _r("GET", "/api/admin/backup", "h_backup", AUTH_ADMIN),
    _r("GET", "/api/admin/users", "h_users_list", AUTH_ADMIN),
    _r("POST", "/api/admin/users", "h_users_create", AUTH_ADMIN),
    _r("PUT", "/api/admin/users/{user_id:int}", "h_users_update", AUTH_ADMIN),
    _r("DELETE", "/api/admin/users/{user_id:int}", "h_users_archive", AUTH_ADMIN),
    _r("POST", "/api/admin/users/{user_id:int}/restore", "h_users_restore", AUTH_ADMIN),
    # --- Admin: Audit & Rollbacks ---
    _r("GET", "/api/admin/audit", "h_audit", AUTH_ADMIN),
    _r("POST", "/api/admin/rollbacks/preview", "h_rollback_preview", AUTH_ADMIN),
    _r("POST", "/api/admin/rollbacks", "h_rollback_commit", AUTH_ADMIN),
    _r("POST", "/api/admin/rollbacks/{batch_id:int}/undo", "h_rollback_undo", AUTH_ADMIN),
    # --- Admin: Curriculum Customization & GitHub Sync ---
    _r("GET", "/api/admin/curriculum", "h_curriculum", AUTH_ADMIN),
    _r("PUT", "/api/admin/curriculum/override", "h_curriculum_override", AUTH_ADMIN),
    _r("POST", "/api/admin/curriculum/custom-skill", "h_custom_skill", AUTH_ADMIN),
    _r("GET", "/api/admin/sync/sources", "h_sync_sources_list", AUTH_ADMIN),
    _r("POST", "/api/admin/sync/sources", "h_sync_sources_save", AUTH_ADMIN),
    _r("POST", "/api/admin/sync/check-all", "h_sync_check_all", AUTH_ADMIN),
    _r("POST", "/api/admin/sync/check", "h_sync_check", AUTH_ADMIN),
    _r("POST", "/api/admin/sync/apply", "h_sync_apply", AUTH_ADMIN),
    _r("POST", "/api/admin/packs/toggle", "h_packs_toggle", AUTH_ADMIN),
    _r("POST", "/api/admin/packs/remove", "h_packs_remove", AUTH_ADMIN),
    _r("POST", "/api/admin/sync/inspect-repo", "h_sync_inspect_repo", AUTH_ADMIN),
    _r("POST", "/api/admin/sync/install-packs", "h_sync_install_packs", AUTH_ADMIN),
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
    """Threaded HTTP server carrying the shared SQLite connection and a bounded worker pool.

    A semaphore caps in-flight request threads at `WC_MAX_CONCURRENT_REQUESTS`
    (default 64). Excess connections wait briefly for a slot and are then refused
    with `503 Service Unavailable` + `Retry-After` instead of spawning unbounded threads.
    """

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

    def send_response(self, code: int, message: Optional[str] = None) -> None:
        self._req_status = int(code)
        super().send_response(code, message)
        req_id = getattr(self, "_req_id", None)
        if req_id:
            self.send_header("X-Request-Id", req_id)

    def log_request(self, code: Any = "-", size: Any = "-") -> None:
        # Access lines are emitted by _finish_request with route templates only.
        return

    def log_error(self, format: str, *args: Any) -> None:  # noqa: A002 - stdlib signature
        # BaseHTTPRequestHandler error messages can embed the raw request line; log only the code.
        code = args[0] if args and isinstance(args[0], int) else None
        log_event("http_protocol_error", level="warning", status=code)

    def log_message(self, format: str, *args: Any) -> None:  # noqa: A002 - stdlib signature
        # Never forward raw request lines / query strings / client addresses to stderr.
        log_event("http_server_message", level="info")

    # --- shared helpers -----------------------------------------------------------

    def _conn(self) -> sqlite3.Connection:
        return self.server.conn

    def _public_dir(self) -> Path:
        return self.server.public_dir

    def _packs_dir(self) -> Optional[Path]:
        return self.server.packs_dir

    def _read_cookie_token(self) -> Optional[str]:
        raw = self.headers.get("Cookie")
        if not raw:
            return None
        cookie = SimpleCookie()
        try:
            cookie.load(raw)
        except Exception:
            return None
        morsel = cookie.get(SESSION_COOKIE_NAME)
        return morsel.value if morsel is not None else None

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

    def _require_admin(self) -> Dict[str, Any]:
        user = self._require_auth()
        if user["role"] != "admin":
            raise ForbiddenError("Admin role required.")
        return user

    def _enforce_policy(self, route: Route) -> Optional[Dict[str, Any]]:
        """Central auth gate driven by route policy metadata (deny-by-default: unknown => admin)."""
        auth_mode = route.auth
        if auth_mode == AUTH_PUBLIC:
            return None
        if auth_mode == AUTH_SESSION:
            return self._require_auth()
        return self._require_admin()

    def _verify_same_origin(self) -> None:
        """Reject cross-origin browser mutations when an Origin header is supplied."""
        origin = (self.headers.get("Origin") or "").strip()
        if not origin:
            return
        host = (self.headers.get("Host") or "").strip().lower()
        if not host:
            return
        parsed = urllib.parse.urlparse(origin)
        if parsed.scheme not in ("http", "https") or not parsed.netloc:
            raise ForbiddenError("Invalid request Origin.")
        if parsed.netloc.lower() != host:
            raise ForbiddenError("Cross-origin requests are not allowed.")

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
        self.send_header("X-Frame-Options", "SAMEORIGIN")
        self.send_header("Referrer-Policy", "same-origin")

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

    def _build_admin_backup_zip(self) -> Tuple[bytes, str]:
        """Create a consistent SQLite backup + local custom packs (`local-custom/`) zip archive."""
        conn = self._conn()
        packs_root = get_packs_dir(self._packs_dir())  # writable (packs-local) dir
        tmp_dir = Path(tempfile.mkdtemp(prefix="wc_backup_"))
        try:
            backup_db_path = tmp_dir / BACKUP_DB_ARCNAME
            with DB_LOCK:
                dest_conn = sqlite3.connect(str(backup_db_path))
                try:
                    conn.backup(dest_conn)
                finally:
                    dest_conn.close()

            buf = io.BytesIO()
            with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
                zf.write(backup_db_path, arcname=BACKUP_DB_ARCNAME)
                local_custom = packs_root / "local-custom"
                if local_custom.is_dir():
                    local_custom_resolved = local_custom.resolve()
                    for item in sorted(local_custom.rglob("*")):
                        if not item.is_file() or item.is_symlink():
                            continue
                        try:
                            rel = item.resolve().relative_to(local_custom_resolved)
                        except ValueError:
                            continue
                        zf.write(item, arcname=f"packs/local-custom/{rel.as_posix()}")

            stamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")
            filename = f"workcurriculum-backup-{stamp}.zip"
            return buf.getvalue(), filename
        finally:
            shutil.rmtree(tmp_dir, ignore_errors=True)

    def _use_secure_cookie(self) -> bool:
        for env_name in ("WC_SECURE_COOKIES", "LC_SECURE_COOKIES"):
            if os.environ.get(env_name, "").strip().lower() in ("1", "true", "yes"):
                return True
        forwarded_proto = (self.headers.get("X-Forwarded-Proto") or "").split(",")[0].strip().lower()
        return forwarded_proto == "https"

    def _session_cookie_header(self, token: str) -> Tuple[str, str]:
        max_age = SESSION_TTL_DAYS * 86400
        secure_attr = "; Secure" if self._use_secure_cookie() else ""
        return (
            "Set-Cookie",
            f"{SESSION_COOKIE_NAME}={token}; HttpOnly; SameSite=Lax; Path=/; Max-Age={max_age}{secure_attr}",
        )

    def _clear_cookie_header(self) -> Tuple[str, str]:
        secure_attr = "; Secure" if self._use_secure_cookie() else ""
        return (
            "Set-Cookie",
            f"{SESSION_COOKIE_NAME}=; HttpOnly; SameSite=Lax; Path=/; Max-Age=0{secure_attr}",
        )

    def _handle_exception(self, exc: Exception) -> None:
        if isinstance(exc, RateLimitError):
            self._send_json(
                exc.status_code,
                {"error": str(exc), "retry_after": exc.retry_after},
                extra_headers=[("Retry-After", str(exc.retry_after))],
            )
        elif isinstance(exc, AppError):
            self._send_json(exc.status_code, {"error": str(exc)})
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
        # Normalize trailing slashes on /api/* routes (e.g. "/api/state/" -> "/api/state").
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
        if ext == ".html":
            self.send_header("Content-Security-Policy", CSP_HEADER)
            self.send_header("Cache-Control", "no-store")
        else:
            self.send_header("Cache-Control", "public, max-age=3600")
        self.end_headers()
        if self.command != "HEAD":
            try:
                self.wfile.write(data)
            except (BrokenPipeError, ConnectionResetError):
                pass

    # --- shared subject resolution --------------------------------------------------

    def _resolve_subject_id(self, user: Dict[str, Any], requested: Optional[int], action: str) -> int:
        """Phase 0 subject rule: self, or any learner when the viewer is an Admin.

        (Phase 1 replaces this with `authz.can_view(viewer, subject)` subtree scoping.)
        """
        if requested is not None and requested != user["id"]:
            if user["role"] != "admin":
                raise ForbiddenError(f"Only admins can {action}.")
            return requested
        return user["id"]

    def _catalog(self, ctx: RequestContext, include_disabled: bool = False) -> Dict[str, Any]:
        return load_catalog(ctx.conn, packs_dir=ctx.packs_dir, include_disabled=include_disabled)

    # --- Health, Auth & Themes ----------------------------------------------------

    def h_health(self, ctx: RequestContext) -> None:
        with DB_LOCK:
            ctx.conn.execute("SELECT 1").fetchone()
        self._send_json(200, {"ok": True})

    def h_themes(self, ctx: RequestContext) -> None:
        self._send_json(200, {"themes": discover_themes(self._public_dir() / "themes")})

    def h_bootstrap_status(self, ctx: RequestContext) -> None:
        self._send_json(200, get_bootstrap_status(ctx.conn, catalog=self._catalog(ctx)))

    def h_bootstrap(self, ctx: RequestContext) -> None:
        body = self._read_json_body()
        user, token = bootstrap_admin(ctx.conn, body.get("name"), body.get("pin"))
        self._req_user = user
        self._send_json(
            201,
            {"user": user, "active_skill_count": 0, "default_view": "admin"},
            extra_headers=[self._session_cookie_header(token)],
        )

    def h_login(self, ctx: RequestContext) -> None:
        body = self._read_json_body()
        user, token = login_user(
            ctx.conn,
            user_id=body.get("user_id"),
            name=body.get("name"),
            pin=body.get("pin", ""),
        )
        self._req_user = user
        active_count = len(get_active_skill_ids(ctx.conn, user["id"]))
        self._send_json(
            200,
            {
                "user": user,
                "active_skill_count": active_count,
                "default_view": compute_default_view(user, active_count),
            },
            extra_headers=[self._session_cookie_header(token)],
        )

    def h_logout(self, ctx: RequestContext) -> None:
        logout_session(ctx.conn, self._read_cookie_token())
        self._send_json(200, {"ok": True}, extra_headers=[self._clear_cookie_header()])

    def h_me(self, ctx: RequestContext) -> None:
        user = ctx.user
        assert user is not None
        active_count = len(get_active_skill_ids(ctx.conn, user["id"]))
        self._send_json(
            200,
            {
                "user": user,
                "preferences": {
                    "themeId": user["themeId"],
                    "theme": user["theme"],
                    "accentColor": user["accentColor"],
                },
                "active_skill_count": active_count,
                "default_view": compute_default_view(user, active_count),
            },
        )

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

    # --- Learner State, Focus Skills & Endorsements --------------------------------

    def h_state(self, ctx: RequestContext) -> None:
        user = ctx.user
        assert user is not None
        target_id = self._resolve_subject_id(
            user, _parse_optional_int(ctx.q("learner_id"), "learner_id"), "inspect another learner's state"
        )
        state = build_learner_state(
            ctx.conn,
            target_id,
            self._catalog(ctx),
            include_approvers=True,
            viewer_is_self=(target_id == user["id"]),
        )
        self._send_json(200, state)

    def h_celebrations_ack(self, ctx: RequestContext) -> None:
        user = ctx.user
        assert user is not None
        body = self._read_json_body()
        scope = str(body.get("scope") or "both").strip().lower()
        source_ids = body.get("source_skill_ids")
        if source_ids is not None and not isinstance(source_ids, list):
            raise ValidationError("source_skill_ids must be a list of skill IDs.")
        celebrations = acknowledge_celebrations(
            ctx.conn, user["id"], self._catalog(ctx), scope=scope, source_skill_ids=source_ids
        )
        self._send_json(200, {"celebrations": celebrations})

    def h_active_toggle(self, ctx: RequestContext) -> None:
        user = ctx.user
        assert user is not None
        body = self._read_json_body()
        active_ids, is_active = toggle_active_skill(
            ctx.conn, user["id"], body.get("skill_id", ""), catalog=self._catalog(ctx)
        )
        self._send_json(200, {"active_skill_ids": active_ids, "is_active": is_active})

    def h_me_trees(self, ctx: RequestContext) -> None:
        user = ctx.user
        assert user is not None
        body = self._read_json_body()
        target_id = self._resolve_subject_id(
            user, _parse_optional_int(body.get("learner_id"), "learner_id"), "update another learner's skill trees"
        )
        result = set_user_tree_visibility(
            ctx.conn,
            target_id,
            body.get("tree_id", ""),
            body.get("visible"),
            catalog=self._catalog(ctx),
        )
        self._send_json(200, result)

    def h_endorse(self, ctx: RequestContext) -> None:
        user = ctx.user
        assert user is not None
        body = self._read_json_body()
        target_learner_id = _parse_int_param(body.get("learner_id", user["id"]), "learner_id")
        skill_id = body.get("skill_id", "")
        approver_id_raw = body.get("approver_id")
        approver_pin = body.get("approver_pin")

        if approver_pin is not None and str(approver_pin) != "":
            if approver_id_raw is None:
                raise ValidationError("approver_id is required when approver_pin is provided.")
            approver = verify_user_pin(ctx.conn, _parse_int_param(approver_id_raw, "approver_id"), str(approver_pin))
            approver_id = approver["id"]
        elif user["role"] == "admin" and (
            approver_id_raw is None or _parse_int_param(approver_id_raw, "approver_id") == user["id"]
        ):
            approver_id = user["id"]
        else:
            raise AuthError("Approver PIN is required for inline sign-off.")

        catalog = self._catalog(ctx)
        endorsement = grant_endorsement(ctx.conn, target_learner_id, skill_id, body.get("level"), approver_id, catalog)
        state = build_learner_state(ctx.conn, target_learner_id, catalog, include_approvers=True)
        updated_skill = next((s for s in state["skills"] if s["id"] == skill_id), None)
        self._send_json(
            201,
            {
                "endorsement": endorsement,
                "skill": updated_skill,
                "progress_summary": state["progress_summary"],
                "eligible_approvers_by_skill": state["eligible_approvers_by_skill"],
            },
        )

    # --- Knowledge Checks ---------------------------------------------------------

    def h_quiz_get(self, ctx: RequestContext) -> None:
        user = ctx.user
        assert user is not None
        domain_id = ctx.params["domain_id"]
        target_id = self._resolve_subject_id(
            user, _parse_optional_int(ctx.q("learner_id"), "learner_id"), "inspect another learner's quiz"
        )
        catalog = self._catalog(ctx)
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
            target_learner_id = self._resolve_subject_id(
                user,
                _parse_int_param(req_learner, "learner_id"),
                "submit placement quizzes for another learner",
            )
        else:
            target_learner_id = user["id"]

        approver_id_raw = body.get("approver_id")
        approver_pin = body.get("approver_pin")
        confirm_immediately = bool(body.get("confirm_immediately", False))

        confirmed_by_admin_id: Optional[int] = None
        if approver_pin is not None and str(approver_pin) != "":
            if approver_id_raw is None:
                raise ValidationError("approver_id is required when approver_pin is provided.")
            # PBKDF2 PIN check runs strictly outside DB_LOCK
            approver = verify_user_pin(ctx.conn, _parse_int_param(approver_id_raw, "approver_id"), str(approver_pin))
            if approver["role"] != "admin":
                raise ForbiddenError("Only an Org Admin can immediately confirm knowledge checks.")
            confirmed_by_admin_id = approver["id"]
        elif confirm_immediately:
            if user["role"] != "admin":
                raise ForbiddenError("Admin session or approver PIN is required for immediate confirmation.")
            if approver_id_raw is not None and _parse_int_param(approver_id_raw, "approver_id") != user["id"]:
                raise AuthError("Approver PIN is required to confirm as another approver.")
            confirmed_by_admin_id = user["id"]
        elif approver_id_raw is not None:
            raise AuthError("Approver PIN is required for inline confirmation.")

        catalog = self._catalog(ctx)
        sub = submit_placement_quiz(
            ctx.conn,
            target_learner_id,
            domain_id,
            body.get("proposals"),
            catalog,
            confirmed_by_admin_id=confirmed_by_admin_id,
        )
        if confirmed_by_admin_id is None:
            self._send_json(201, {"submission": sub, "confirmed": False})
            return
        endorsed_count = sum(1 for p in sub["proposals"] if float(p.get("proposed_level", 0.0)) > 0.0)
        state = build_learner_state(ctx.conn, target_learner_id, catalog, include_approvers=False)
        self._send_json(
            201,
            {
                "submission": sub,
                "confirmed": True,
                "endorsed_count": endorsed_count,
                "progress_summary": state["progress_summary"],
            },
        )

    def h_placements_list(self, ctx: RequestContext) -> None:
        self._send_json(200, {"placements": list_pending_placements(ctx.conn, self._catalog(ctx))})

    def h_placement_review(self, ctx: RequestContext) -> None:
        admin = ctx.user
        assert admin is not None
        body = self._read_json_body()
        res = review_placement_submission(
            ctx.conn, ctx.params["submission_id"], admin["id"], body.get("decisions"), self._catalog(ctx)
        )
        self._send_json(200, res)

    # --- Admin: Backup & Users ------------------------------------------------------

    def h_backup(self, ctx: RequestContext) -> None:
        zip_bytes, filename = self._build_admin_backup_zip()
        self._send_binary(
            200,
            zip_bytes,
            "application/zip",
            extra_headers=[("Content-Disposition", f'attachment; filename="{filename}"')],
        )

    def h_users_list(self, ctx: RequestContext) -> None:
        self._send_json(200, {"users": list_admin_users_with_stats(ctx.conn)})

    def h_users_create(self, ctx: RequestContext) -> None:
        body = self._read_json_body()
        created = create_user(ctx.conn, body.get("name"), body.get("role"), body.get("pin"))
        self._send_json(201, {"user": created})

    def h_users_update(self, ctx: RequestContext) -> None:
        body = self._read_json_body()
        updated = update_user(
            ctx.conn,
            ctx.params["user_id"],
            name=body.get("name"),
            role=body.get("role"),
            pin=body.get("pin"),
        )
        self._send_json(200, {"user": updated})

    def h_users_archive(self, ctx: RequestContext) -> None:
        admin = ctx.user
        assert admin is not None
        archived = delete_user(ctx.conn, ctx.params["user_id"], admin["id"])
        self._send_json(200, {"ok": True, "archived": True, "user": archived})

    def h_users_restore(self, ctx: RequestContext) -> None:
        restored = restore_user(ctx.conn, ctx.params["user_id"])
        self._send_json(200, {"ok": True, "user": restored})

    # --- Admin: Audit & Rollbacks ---------------------------------------------------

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

    # --- Admin: Curriculum Customization & GitHub Sync ------------------------------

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
        )
        self._send_json(201, {"skill": created})

    def h_sync_sources_list(self, ctx: RequestContext) -> None:
        self._send_json(200, {"sources": list_pack_sources(ctx.conn)})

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
        if route.auth not in (AUTH_PUBLIC, AUTH_SESSION, AUTH_ADMIN):
            raise RuntimeError(f"Route {route.method} {route.template} has unknown auth policy {route.auth!r}")


_validate_route_table()


def run_server(
    host: Optional[str] = None,
    port: Optional[int] = None,
    db_path: Optional[Path] = None,
    public_dir: Path = PUBLIC_DIR,
    packs_dir: Optional[Path] = None,
) -> None:
    bind_host = host or os.environ.get("HOST", "0.0.0.0")
    bind_port = port if port is not None else int(os.environ.get("PORT", "8080"))
    conn = init_db(get_connection(db_path))
    httpd = WorkCurriculumServer(
        (bind_host, bind_port),
        WorkCurriculumHandler,
        conn=conn,
        public_dir=public_dir,
        packs_dir=packs_dir,
    )

    def _handle_sigterm(_signum: int, _frame: Any) -> None:
        # Run shutdown() on a daemon thread so serve_forever() exits cleanly under Docker SIGTERM.
        threading.Thread(target=httpd.shutdown, daemon=True).start()

    prev_sigterm = None
    if threading.current_thread() is threading.main_thread() and hasattr(signal, "SIGTERM"):
        prev_sigterm = signal.signal(signal.SIGTERM, _handle_sigterm)

    log_event(
        "server_start",
        host=bind_host,
        port=bind_port,
        max_concurrent_requests=httpd.max_concurrent_requests,
    )
    print(f"WorkCurriculum listening on http://{bind_host}:{bind_port}", flush=True)
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        if prev_sigterm is not None:
            signal.signal(signal.SIGTERM, prev_sigterm)
        httpd.server_close()
        with DB_LOCK:
            try:
                conn.execute("PRAGMA wal_checkpoint(TRUNCATE);")
            except sqlite3.Error:
                pass
            conn.close()
        log_event("server_stop")


if __name__ == "__main__":
    run_server()
